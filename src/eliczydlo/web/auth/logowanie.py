"""Przebieg logowania: hasło, potem drugi składnik.

Funkcje nie znają HTTP: dostają połączenie `web.db`, adres klienta i
chwilę, zwracają rozstrzygnięcie. Każda próba — także odrzucona przez
dławienie albo blokadę — zostawia jeden wpis w dzienniku logowań.

Kolejność przy haśle: dławienie adresu (przed sprawdzeniem hasła, więc
zablokowany adres nie zgaduje dalej; decyzja i wpis próby, liczonej od
razu jak błąd, w jednej transakcji — `magazyn.zarezerwuj_probe_hasla`,
więc równoległa seria nie przekracza dławienia) → konto i hasło (nieznany login
kosztuje tyle samo co złe hasło) → blokada konta (ujawniana dopiero po
poprawnym haśle) → drugi składnik musi istnieć.

Przy drugim składniku: pobranie próby z licznika konta (atomowo, razem ze
sprawdzeniem blokady i limitu) → weryfikacja → przy błędzie, gdy licznik
doszedł do `BLEDY_DRUGIEGO_DO_BLOKADY`, twarda blokada na `CZAS_BLOKADY`
(i usunięcie sesji konta); przy sukcesie licznik od zera, o ile blokada
nie zapadła w międzyczasie. Wyjątek po pobraniu próby rozlicza ją jak
błąd (`_rozlicz_przerwana`), a próbę, po której padł proces, rozlicza
następne pobranie po `CZAS_ZAWIESZENIA_PROBY` (`magazyn.pobierz_probe_drugiego`).
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.konta import magazyn
from eliczydlo.web.auth import haslo as auth_haslo
from eliczydlo.web.auth import kody, passkey, polityka, totp

if TYPE_CHECKING:
    import sqlite3


@dataclass(frozen=True)
class Klient:
    """Adres z `X-Real-IP` (Caddy) i jego klucz dławienia."""

    adres: str
    klucz: str


def klient(adres: str) -> Klient:
    """`ValueError`, gdy napis nie jest adresem IP."""
    return Klient(adres=adres.strip(), klucz=polityka.klucz_adresu(adres))


def _wpis(
    conn: sqlite3.Connection,
    k: Klient,
    login: str,
    etap: magazyn.EtapLogowania,
    wynik: magazyn.WynikLogowania,
    powod: str,
    teraz: datetime,
) -> None:
    magazyn.zapisz_logowanie(
        conn,
        teraz=teraz,
        login=login,
        adres=k.adres,
        klucz_adresu=k.klucz,
        etap=etap,
        wynik=wynik,
        powod=powod,
    )


@dataclass(frozen=True)
class WynikHasla:
    rodzaj: Literal["dalej", "zle", "dlawienie", "blokada", "brak_drugiego"]
    konto_id: int | None = None
    #: `dlawienie`: od kiedy wolno spróbować; `blokada`: do kiedy trwa.
    do: datetime | None = None


def sprawdz_haslo(
    conn: sqlite3.Connection,
    *,
    login: str,
    haslo: str,
    k: Klient,
    teraz: datetime,
    etap: Literal["haslo", "rejestracja"] = "haslo",
    wymagaj_drugiego: bool = True,
) -> WynikHasla:
    def dlawiony_do(bledy: list[datetime]) -> datetime | None:
        od = polityka.dozwolona_od(bledy)
        return od if od is not None and teraz < od else None

    # Próba liczy się jak błąd, zanim hasło zostanie sprawdzone (atomowo z
    # decyzją o dławieniu), więc równoległa seria nie ominie dławienia.
    wpis, do = magazyn.zarezerwuj_probe_hasla(
        conn,
        teraz=teraz,
        okno_od=teraz - polityka.OKNO_DLAWIENIA,
        login=login,
        adres=k.adres,
        klucz_adresu=k.klucz,
        etap=etap,
        dlawiony_do=dlawiony_do,
    )
    if do is not None:
        return WynikHasla("dlawienie", do=do)

    def koniec(wynik: magazyn.WynikLogowania, powod: str) -> None:
        magazyn.zakoncz_probe_hasla(conn, wpis, wynik=wynik, powod=powod)

    konto = magazyn.konto_po_loginie(conn, login)
    if konto is None:
        auth_haslo.wyrownaj_czas(haslo)
        koniec("odmowa", "zle_haslo")
        return WynikHasla("zle")
    if not auth_haslo.zgodne(konto.haslo_hash, haslo):
        koniec("odmowa", "zle_haslo")
        return WynikHasla("zle")
    if konto.zablokowane_do is not None and teraz < konto.zablokowane_do:
        koniec("blokada", "konto_zablokowane")
        return WynikHasla("blokada", konto_id=konto.id, do=konto.zablokowane_do)
    if wymagaj_drugiego and not magazyn.drugie_skladniki(conn, konto.id):
        koniec("odmowa", "brak_drugiego_skladnika")
        return WynikHasla("brak_drugiego", konto_id=konto.id)
    koniec("sukces", "haslo_poprawne")
    return WynikHasla("dalej", konto_id=konto.id)


@dataclass(frozen=True)
class WynikDrugiego:
    """`wstrzymane`: limit prób pobrały równoległe żądania, które jeszcze
    trwają — ta próba nie została zweryfikowana."""

    rodzaj: Literal["sukces", "zle", "blokada", "wstrzymane"]
    #: `zle`: ile prób zostało do blokady; `blokada`: do kiedy.
    pozostalo: int = 0
    do: datetime | None = None


def _zablokowane_do(conn: sqlite3.Connection, konto_id: int, teraz: datetime) -> datetime | None:
    """Do kiedy trwa blokada konta (`None`: nie trwa). Czytane od nowa, bo
    blokada mogła zapaść przed chwilą w równoległym żądaniu."""
    konto = magazyn.konto_po_id(conn, konto_id)
    if konto is None or konto.zablokowane_do is None or teraz >= konto.zablokowane_do:
        return None
    return konto.zablokowane_do


def _rozstrzygnij(
    conn: sqlite3.Connection,
    *,
    konto_id: int,
    k: Klient,
    teraz: datetime,
    weryfikacja: Callable[[magazyn.Konto], str | None],
) -> WynikDrugiego:
    """`weryfikacja` zwraca powód sukcesu (`totp`, `kod_zapasowy`,
    `passkey`) albo `None` przy złym składniku.

    Próba jest pobierana z licznika konta PRZED weryfikacją, atomowo
    (`magazyn.pobierz_probe_drugiego`): na okres blokady zweryfikuje się
    najwyżej `BLEDY_DRUGIEGO_DO_BLOKADY` składników, ile by równoległych
    żądań nie przyszło, a sukces po zapadnięciu blokady nie jest uznawany
    (`magazyn.potwierdz_drugi_skladnik`)."""
    konto = magazyn.konto_po_id(conn, konto_id)
    if konto is None:
        raise ValueError(f"Nie ma konta nr {konto_id}.")
    limit = polityka.BLEDY_DRUGIEGO_DO_BLOKADY
    nr_proby = magazyn.pobierz_probe_drugiego(
        conn,
        konto.id,
        teraz=teraz,
        limit=limit,
        czas_blokady=polityka.CZAS_BLOKADY,
        zawieszona_po=polityka.CZAS_ZAWIESZENIA_PROBY,
    )
    if nr_proby is None:
        do = _zablokowane_do(conn, konto.id, teraz)
        if do is None:
            _wpis(conn, k, konto.login, "drugi_skladnik", "odmowa", "limit_prob_w_toku", teraz)
            return WynikDrugiego("wstrzymane")
        _wpis(conn, k, konto.login, "drugi_skladnik", "blokada", "konto_zablokowane", teraz)
        return WynikDrugiego("blokada", do=do)
    try:
        return _po_pobraniu(
            conn, konto=konto, nr_proby=nr_proby, k=k, teraz=teraz, weryfikacja=weryfikacja
        )
    except BaseException:
        _rozlicz_przerwana(conn, konto, k, teraz)
        raise


def _rozlicz_przerwana(conn: sqlite3.Connection, konto: magazyn.Konto, k: Klient, teraz: datetime) -> None:
    """Wyjątek między pobraniem próby a jej rozstrzygnięciem: pobrana
    próba liczy się jak błąd, a gdy to był ostatni błąd z limitu, konto
    dostaje zwykłą blokadę (bez tego pięć takich wyjątków zostawiłoby
    licznik na limicie bez blokady, a każde następne żądanie dostawałoby
    `wstrzymane`). `zablokuj_po_bledach`
    nic nie robi, gdy licznik jest poniżej limitu albo wyzerowany. Błąd
    samego rozliczenia (np. zablokowana baza) nie przesłania pierwotnego
    wyjątku: wtedy próbę rozliczy `pobierz_probe_drugiego` po
    `CZAS_ZAWIESZENIA_PROBY`."""
    with contextlib.suppress(Exception):
        magazyn.zablokuj_po_bledach(
            conn,
            konto.id,
            do=teraz + polityka.CZAS_BLOKADY,
            limit=polityka.BLEDY_DRUGIEGO_DO_BLOKADY,
        )
    with contextlib.suppress(Exception):
        _wpis(conn, k, konto.login, "drugi_skladnik", "odmowa", "blad_weryfikacji", teraz)


def _po_pobraniu(
    conn: sqlite3.Connection,
    *,
    konto: magazyn.Konto,
    nr_proby: int,
    k: Klient,
    teraz: datetime,
    weryfikacja: Callable[[magazyn.Konto], str | None],
) -> WynikDrugiego:
    limit = polityka.BLEDY_DRUGIEGO_DO_BLOKADY
    powod = weryfikacja(konto)
    if powod is not None:
        if not magazyn.potwierdz_drugi_skladnik(conn, konto.id, teraz=teraz):
            # Dobry składnik, ale blokada zapadła w trakcie weryfikacji.
            do = _zablokowane_do(conn, konto.id, teraz)
            if do is None:
                # Blokady już nie ma (np. `konto-odblokuj` w trakcie): nie
                # raportujemy blokady, której nie ma, składnika nie uznajemy.
                _wpis(conn, k, konto.login, "drugi_skladnik", "odmowa", f"{powod}_po_blokadzie", teraz)
                return WynikDrugiego("wstrzymane")
            _wpis(conn, k, konto.login, "drugi_skladnik", "blokada", f"{powod}_po_blokadzie", teraz)
            return WynikDrugiego("blokada", do=do)
        _wpis(conn, k, konto.login, "drugi_skladnik", "sukces", powod, teraz)
        return WynikDrugiego("sukces")
    do = teraz + polityka.CZAS_BLOKADY
    if magazyn.zablokuj_po_bledach(conn, konto.id, do=do, limit=limit):
        _wpis(conn, k, konto.login, "drugi_skladnik", "blokada", "zablokowano_po_bledach", teraz)
        return WynikDrugiego("blokada", do=do)
    # Nie doszło do blokady z tego żądania, ale równoległe mogło ją właśnie
    # założyć: wtedy „zostało prób: N” byłoby nieprawdą.
    zalozona = _zablokowane_do(conn, konto.id, teraz)
    if zalozona is not None:
        _wpis(conn, k, konto.login, "drugi_skladnik", "blokada", "konto_zablokowane", teraz)
        return WynikDrugiego("blokada", do=zalozona)
    _wpis(conn, k, konto.login, "drugi_skladnik", "odmowa", "zly_drugi_skladnik", teraz)
    return WynikDrugiego("zle", pozostalo=max(0, limit - nr_proby))


def drugi_skladnik_kod(
    conn: sqlite3.Connection,
    klucz_totp: bytes,
    *,
    konto_id: int,
    kod: str,
    k: Klient,
    teraz: datetime,
) -> WynikDrugiego:
    """Kod z aplikacji TOTP (6 cyfr) albo kod zapasowy (`xxxxx-xxxxx`)."""

    def weryfikacja(konto: magazyn.Konto) -> str | None:
        if kody.wyglada_na_kod(kod):
            kod_id = kody.pasujacy(kod, magazyn.niezuzyte_kody_zapasowe(conn, konto.id))
            if kod_id is not None and magazyn.zuzyj_kod_zapasowy(conn, kod_id, teraz=teraz):
                return "kod_zapasowy"
            return None
        for skladnik in magazyn.drugie_skladniki(conn, konto.id):
            if skladnik.rodzaj != "totp":
                continue
            sekret = totp.odszyfruj(klucz_totp, konto.id, skladnik.dane)
            krok = totp.krok(sekret, kod, teraz, ostatni_krok=int(skladnik.dane["ostatni_krok"]))
            if krok is not None and magazyn.zmien_dane_skladnika(
                conn, skladnik.id, {**skladnik.dane, "ostatni_krok": krok}, poprzednie=skladnik.dane
            ):
                return "totp"
        return None

    return _rozstrzygnij(conn, konto_id=konto_id, k=k, teraz=teraz, weryfikacja=weryfikacja)


def drugi_skladnik_passkey(
    conn: sqlite3.Connection,
    *,
    konto_id: int,
    odpowiedz: dict[str, Any],
    wyzwanie: str,
    rp_id: str,
    origin: str,
    k: Klient,
    teraz: datetime,
) -> WynikDrugiego:
    def weryfikacja(konto: magazyn.Konto) -> str | None:
        try:
            id_poswiadczenia = passkey.identyfikator(odpowiedz)
        except NieprawidloweDaneError:
            return None
        for skladnik in magazyn.drugie_skladniki(conn, konto.id):
            if skladnik.rodzaj != "webauthn" or skladnik.dane.get("id") != id_poswiadczenia:
                continue
            try:
                licznik = passkey.zweryfikuj_logowanie(
                    odpowiedz, wyzwanie=wyzwanie, rp_id=rp_id, origin=origin, skladnik=skladnik.dane
                )
            except NieprawidloweDaneError:
                return None
            if magazyn.zmien_dane_skladnika(
                conn, skladnik.id, {**skladnik.dane, "licznik": licznik}, poprzednie=skladnik.dane
            ):
                return "passkey"
            return None
        return None

    return _rozstrzygnij(conn, konto_id=konto_id, k=k, teraz=teraz, weryfikacja=weryfikacja)


def odnotuj_rejestracje(
    conn: sqlite3.Connection, *, login: str, k: Klient, powod: str, teraz: datetime, udana: bool
) -> None:
    _wpis(conn, k, login, "rejestracja", "sukces" if udana else "odmowa", powod, teraz)


def odnotuj_wylogowanie(conn: sqlite3.Connection, *, login: str, k: Klient, teraz: datetime) -> None:
    _wpis(conn, k, login, "wylogowanie", "sukces", "wylogowanie", teraz)
