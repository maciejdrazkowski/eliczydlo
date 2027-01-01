"""Logowanie hasłem i drugim składnikiem (TOTP, kod zapasowy, passkey), z dławieniem i blokadą konta.

Każda próba zostawia ślad w dzienniku. Próba hasła i próba drugiego składnika są pobierane z licznika
PRZED sprawdzeniem (`silnik.baza.konta`), więc równoległe żądania nie sprawdzą więcej, niż pozwala
dławienie i blokada. Blokada konta zapada dopiero po poprawnym haśle i kilku złych drugich składnikach,
bo wtedy hasło mogło wyciec.

Powody wyniku: pusty (sukces), `zle_dane`, `dlawienie`, `blokada`, `zle_drugi`, `brak_skladnika`
i `wstrzymane` (limit prób pobrały równoległe żądania, które jeszcze trwają; ta próba nie została sprawdzona).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from fastapi import Request

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import haslo, kody, passkey, polityka, totp

#: Ten sam nagłówek, który ustawia Caddy: strona ufa tylko jemu.
NAGLOWEK_ADRESU = "X-Real-IP"

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Klient:
    adres: str
    klucz: str


@dataclass(frozen=True, slots=True)
class Wynik:
    """`powod` pusty oznacza sukces; wtedy `konto_id` jest ustawiony. `pozostalo` to ile złych drugich
    składników zostało do blokady, gdy powód to `zle_drugi`."""

    konto_id: int | None
    powod: str
    pozostalo: int = 0


@dataclass(frozen=True, slots=True)
class _Zgodny:
    """Składnik, który przeszedł weryfikację bez zapisu. `zuzyj` zapisuje jego zużycie i zwraca `False`,
    gdy składnik zmienił się wcześniej, czyli przegrał równoległe żądanie."""

    powod: str
    zuzyj: Callable[[], bool]


def klient(request: Request) -> Klient | None:
    """Klient z `X-Real-IP`. `None`, gdy nagłówka nie ma albo nie jest adresem IP."""
    surowy = request.headers.get(NAGLOWEK_ADRESU, "").strip()
    if not surowy:
        return None
    try:
        klucz = polityka.klucz_adresu(surowy)
    except ValueError:
        return None
    return Klient(adres=surowy, klucz=klucz)


def _wpis(
    conn: konta.Polaczenie,
    *,
    teraz: datetime,
    login: str,
    klient: Klient,
    etap: str,
    wynik: str,
    powod: str,
) -> None:
    konta.zapisz_logowanie(
        conn,
        teraz=teraz,
        login=login,
        adres=klient.adres,
        klucz_adresu=klient.klucz,
        etap=etap,
        wynik=wynik,
        powod=powod,
    )


def _zablokowane(konto: konta.Konto, teraz: datetime) -> bool:
    return konto.zablokowane_do is not None and konto.zablokowane_do > chwila_utc(teraz)


def _zablokowane_do(conn: konta.Polaczenie, konto_id: int, teraz: datetime) -> str | None:
    """Do kiedy trwa blokada konta (`None`: nie trwa). Czytane od nowa, bo blokada mogła zapaść
    przed chwilą w równoległym żądaniu."""
    konto = konta.konto_po_id(conn, konto_id)
    if konto is None or not _zablokowane(konto, teraz):
        return None
    return konto.zablokowane_do


def sprawdz_haslo(
    conn: konta.Polaczenie,
    *,
    login: str,
    haslo_podane: str,
    klient: Klient,
    teraz: datetime,
    etap: str = "haslo",
) -> Wynik:
    """Hasło konta. Próba liczy się jak błąd, zanim hasło zostanie sprawdzone (atomowo z decyzją
    o dławieniu), więc równoległa seria nie ominie dławienia. Link rejestracji drugiego składnika
    przekazuje `etap="rejestracja"`, bo jego próby liczą się do dławienia tak samo."""

    def dlawiony_do(bledy: list[datetime]) -> datetime | None:
        dozwolona = polityka.dozwolona_od(bledy)
        return dozwolona if dozwolona is not None and teraz < dozwolona else None

    wpis, do = konta.zarezerwuj_probe_hasla(
        conn,
        teraz=teraz,
        okno_od=teraz - polityka.OKNO_DLAWIENIA,
        login=login,
        adres=klient.adres,
        klucz_adresu=klient.klucz,
        etap=etap,
        dlawiony_do=dlawiony_do,
    )
    if do is not None:
        return Wynik(None, "dlawienie")

    def koniec(wynik: str, powod: str) -> None:
        konta.zakoncz_probe_hasla(conn, wpis, wynik=wynik, powod=powod)

    konto = konta.konto_po_loginie(conn, login)
    if konto is None:
        # Bez konta nie ma skrótu do porównania. Liczymy skrót atrapy, żeby czas odpowiedzi nie zdradzał loginu.
        haslo.wyrownaj(haslo_podane)
        koniec("odmowa", "zle_haslo")
        return Wynik(None, "zle_dane")
    if not haslo.zgodne(konto.haslo_hash, haslo_podane):
        koniec("odmowa", "zle_haslo")
        return Wynik(None, "zle_dane")
    if _zablokowane(konto, teraz):
        koniec("blokada", "blokada")
        return Wynik(None, "blokada")
    koniec("sukces", "haslo_poprawne")
    return Wynik(konto.id, "")


def _rozstrzygnij(
    conn: konta.Polaczenie,
    *,
    konto_id: int,
    k: Klient,
    teraz: datetime,
    weryfikacja: Callable[[], _Zgodny | None],
) -> Wynik:
    """`weryfikacja` sprawdza składnik bez zapisu i zwraca `_Zgodny` albo `None` przy złym składniku.

    Próba jest pobierana z licznika konta PRZED weryfikacją, atomowo (`konta.pobierz_probe_drugiego`):
    na okres blokady zweryfikuje się najwyżej `BLEDY_DRUGIEGO_DO_BLOKADY` składników, ile by równoległych
    żądań nie przyszło. Zużycie składnika idzie dopiero po weryfikacji, w `konta.zuzyj_drugi_skladnik`,
    razem z wyzerowaniem licznika. Sukces po zapadnięciu blokady nie jest uznawany."""
    konto = konta.konto_po_id(conn, konto_id)
    if konto is None:
        raise ValueError(f"Nie ma konta nr {konto_id}.")
    nr_proby = konta.pobierz_probe_drugiego(
        conn,
        konto.id,
        teraz=teraz,
        limit=polityka.BLEDY_DRUGIEGO_DO_BLOKADY,
        czas_blokady=polityka.CZAS_BLOKADY,
        zawieszona_po=polityka.CZAS_ZAWIESZENIA_PROBY,
    )
    if nr_proby is None:
        if _zablokowane_do(conn, konto.id, teraz) is None:
            _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="odmowa", powod="limit_prob_w_toku")
            return Wynik(None, "wstrzymane")
        _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="blokada", powod="konto_zablokowane")
        return Wynik(None, "blokada")
    try:
        return _po_pobraniu(conn, konto=konto, nr_proby=nr_proby, k=k, teraz=teraz, weryfikacja=weryfikacja)
    except BaseException:
        _rozlicz_przerwana(conn, konto, k, teraz)
        raise


def _rozlicz_przerwana(conn: konta.Polaczenie, konto: konta.Konto, k: Klient, teraz: datetime) -> None:
    """Wyjątek między pobraniem próby a jej rozstrzygnięciem: pobrana próba liczy się jak błąd, a gdy to był
    ostatni błąd z limitu, konto dostaje zwykłą blokadę. Bez tego taki wyjątek zostawiłby licznik na limicie
    bez blokady i każde następne żądanie dostawałoby `wstrzymane`. Błąd samego rozliczenia nie przesłania
    pierwotnego wyjątku: wtedy próbę rozliczy pobranie po `CZAS_ZAWIESZENIA_PROBY`."""
    try:
        konta.zablokuj_po_bledach(
            conn,
            konto.id,
            do=teraz + polityka.CZAS_BLOKADY,
            limit=polityka.BLEDY_DRUGIEGO_DO_BLOKADY,
        )
    except Exception:
        _LOG.exception("Nie udało się rozliczyć przerwanej próby drugiego składnika konta nr %s.", konto.id)
    try:
        _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="odmowa", powod="blad_weryfikacji")
    except Exception:
        _LOG.exception("Nie udało się zapisać w dzienniku przerwanej próby drugiego składnika konta nr %s.", konto.id)


def _po_pobraniu(
    conn: konta.Polaczenie,
    *,
    konto: konta.Konto,
    nr_proby: int,
    k: Klient,
    teraz: datetime,
    weryfikacja: Callable[[], _Zgodny | None],
) -> Wynik:
    limit = polityka.BLEDY_DRUGIEGO_DO_BLOKADY
    zgodny = weryfikacja()
    if zgodny is not None:
        stan = konta.zuzyj_drugi_skladnik(conn, konto.id, zgodny.zuzyj, teraz=teraz)
        if stan == konta.ZUZYTO:
            _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="sukces", powod=zgodny.powod)
            return Wynik(konto.id, "")
        if stan == konta.ZABLOKOWANE:
            # Dobry składnik, ale blokada zapadła w trakcie weryfikacji: sukcesu nie uznajemy.
            if _zablokowane_do(conn, konto.id, teraz) is None:
                # Blokady już nie ma (np. `konto-odblokuj` w trakcie), więc nie raportujemy blokady, której nie ma.
                _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="odmowa", powod=f"{zgodny.powod}_po_blokadzie")
                return Wynik(None, "wstrzymane")
            _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="blokada", powod=f"{zgodny.powod}_po_blokadzie")
            return Wynik(None, "blokada")
        # `PRZEGRANY`: równoległe żądanie zużyło ten składnik i wyzerowało licznik w tym samym zapisie. Liczy się
        # jak zły składnik, ale na wyzerowanym liczniku `zablokuj_po_bledach` konta nie zablokuje.
    if konta.zablokuj_po_bledach(conn, konto.id, do=teraz + polityka.CZAS_BLOKADY, limit=limit):
        _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="blokada", powod="blokada")
        return Wynik(None, "blokada")
    # Nie doszło do blokady z tego żądania, ale równoległe mogło ją właśnie założyć: wtedy „zostało prób”
    # byłoby nieprawdą.
    if _zablokowane_do(conn, konto.id, teraz) is not None:
        _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="blokada", powod="konto_zablokowane")
        return Wynik(None, "blokada")
    _wpis(conn, teraz=teraz, login=konto.login, klient=k, etap="drugi_skladnik", wynik="odmowa", powod="zle_drugi_skladnik")
    return Wynik(None, "zle_drugi", pozostalo=max(0, limit - nr_proby))


def sprawdz_drugi(
    conn: konta.Polaczenie,
    klucz_totp: bytes,
    *,
    konto: konta.Konto,
    kod: str,
    klient: Klient,
    teraz: datetime,
) -> Wynik:
    """Kod z aplikacji TOTP. `brak_skladnika`, gdy konto nie ma TOTP (nie liczy się do blokady)."""
    if konta.drugi_skladnik_totp(conn, konto.id) is None and not _zablokowane(konto, teraz):
        return Wynik(None, "brak_skladnika")

    def weryfikacja() -> _Zgodny | None:
        skladnik = konta.drugi_skladnik_totp(conn, konto.id)
        if skladnik is None:
            return None
        dane = _dane_skladnika(skladnik.dane)
        ostatni_krok = dane.get("ostatni_krok")
        if not isinstance(ostatni_krok, int):
            raise ValueError("Składnik TOTP nie ma numeru ostatniego kroku.")
        sekret = totp.odszyfruj(klucz_totp, konto.id, dane)
        nowy_krok = totp.krok(sekret, kod, teraz, ostatni_krok=ostatni_krok)
        if nowy_krok is None:
            return None

        def zuzyj() -> bool:
            return konta.zmien_dane_skladnika(conn, skladnik.id, {**dane, "ostatni_krok": nowy_krok}, poprzednie=skladnik.dane)

        return _Zgodny("totp", zuzyj)

    return _rozstrzygnij(conn, konto_id=konto.id, k=klient, teraz=teraz, weryfikacja=weryfikacja)


def sprawdz_kod_zapasowy(
    conn: konta.Polaczenie,
    *,
    konto: konta.Konto,
    kod: str,
    klient: Klient,
    teraz: datetime,
) -> Wynik:
    """Kod zapasowy działa raz. Dopasowanie idzie bez blokady zapisu, a zużycie (`konta.zuzyj_kod_zapasowy`)
    w jednym bloku z wyzerowaniem licznika. Drugie żądanie z tym samym kodem dostaje `False` i nie przejdzie."""

    def weryfikacja() -> _Zgodny | None:
        kod_id = kody.znajdz_kod(conn, konto.id, kod)
        if kod_id is None:
            return None
        return _Zgodny("kod_zapasowy", lambda: konta.zuzyj_kod_zapasowy(conn, kod_id, teraz=teraz))

    return _rozstrzygnij(conn, konto_id=konto.id, k=klient, teraz=teraz, weryfikacja=weryfikacja)


def sprawdz_passkey(
    conn: konta.Polaczenie,
    *,
    konto: konta.Konto,
    odpowiedz: Mapping[str, object],
    wyzwanie: str,
    rp_id: str,
    origin: str,
    klient: Klient,
    teraz: datetime,
) -> Wynik:
    """Podpis passkey. Składnik wskazuje identyfikator z odpowiedzi; nowy licznik zapisuje się od razu,
    pod warunkiem że składnik nie zmienił się w międzyczasie."""

    def weryfikacja() -> _Zgodny | None:
        try:
            identyfikator = passkey.identyfikator_odpowiedzi(odpowiedz)
            wybrany = next(
                w
                for w in konta.drugie_skladniki(conn, konto.id)
                if w.rodzaj == passkey.RODZAJ
                and passkey.z_danych(_dane_skladnika(w.dane)).identyfikator == identyfikator
            )
            skladnik = passkey.z_danych(_dane_skladnika(wybrany.dane))
            licznik = passkey.zweryfikuj_logowanie(
                odpowiedz, wyzwanie=wyzwanie, rp_id=rp_id, origin=origin, skladnik=skladnik
            )
        except Odmowa as blad:
            # Przyczyna idzie do logu, bo bez niej zły rp_id, origin albo cofnięty licznik wygląda jak zły składnik
            _LOG.warning(
                "Odrzucono logowanie passkey konta nr %s: %s (%s). Przyczyna biblioteki: %r",
                konto.id,
                blad.kod,
                blad.komunikat,
                blad.__cause__,
            )
            return None
        except StopIteration:
            _LOG.warning("Logowanie passkey konta nr %s wskazuje składnik, którego konto nie ma.", konto.id)
            return None
        nowy = passkey.SkladnikPasskey(identyfikator=skladnik.identyfikator, klucz=skladnik.klucz, licznik=licznik)

        def zuzyj() -> bool:
            return konta.zmien_dane_skladnika(conn, wybrany.id, nowy.dane(), poprzednie=wybrany.dane)

        return _Zgodny("passkey", zuzyj)

    return _rozstrzygnij(conn, konto_id=konto.id, k=klient, teraz=teraz, weryfikacja=weryfikacja)


def skladniki_passkey(conn: konta.Polaczenie, konto_id: int) -> tuple[passkey.SkladnikPasskey, ...]:
    """Passkey konta w postaci do weryfikacji i do `allow_credentials`."""
    return tuple(
        passkey.z_danych(_dane_skladnika(wiersz.dane))
        for wiersz in konta.drugie_skladniki(conn, konto_id)
        if wiersz.rodzaj == passkey.RODZAJ
    )


def _dane_skladnika(tekst: str) -> dict[str, object]:
    surowe = json.loads(tekst)
    if not isinstance(surowe, dict):
        raise ValueError("Dane składnika nie są obiektem.")
    return {str(klucz): wartosc for klucz, wartosc in surowe.items()}
