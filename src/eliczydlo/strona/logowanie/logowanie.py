"""Logowanie hasłem i drugim składnikiem (TOTP, kod zapasowy, passkey), z dławieniem i blokadą konta.

Każda próba zostawia ślad w dzienniku. Dławienie liczy błędne hasła z klucza adresu, a blokada
konta zapada dopiero po poprawnym haśle i kilku złych drugich składnikach, bo wtedy hasło mogło wyciec.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from fastapi import Request

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import haslo, kody, passkey, polityka, totp

#: Ten sam nagłówek, który ustawia Caddy: strona ufa tylko jemu.
NAGLOWEK_ADRESU = "X-Real-IP"


@dataclass(frozen=True, slots=True)
class Klient:
    adres: str
    klucz: str


@dataclass(frozen=True, slots=True)
class Wynik:
    """`powod` pusty oznacza sukces; wtedy `konto_id` jest ustawiony."""

    konto_id: int | None
    powod: str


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


def sprawdz_haslo(
    conn: konta.Polaczenie,
    *,
    login: str,
    haslo_podane: str,
    klient: Klient,
    teraz: datetime,
) -> Wynik:
    od = teraz - polityka.OKNO_DLAWIENIA
    bledy = [datetime.fromisoformat(t) for t in konta.bledy_hasla_adresu(conn, klient.klucz, od=od)]
    dozwolona = polityka.dozwolona_od(bledy)
    if dozwolona is not None and teraz < dozwolona:
        _wpis(conn, teraz=teraz, login=login, klient=klient, etap="haslo", wynik="odmowa", powod="dlawienie")
        return Wynik(None, "dlawienie")
    konto = konta.konto_po_loginie(conn, login)
    if konto is None or not haslo.zgodne(konto.haslo_hash, haslo_podane):
        _wpis(conn, teraz=teraz, login=login, klient=klient, etap="haslo", wynik="odmowa", powod="zle_haslo")
        return Wynik(None, "zle_dane")
    if _zablokowane(konto, teraz):
        _wpis(conn, teraz=teraz, login=login, klient=klient, etap="haslo", wynik="blokada", powod="blokada")
        return Wynik(None, "blokada")
    return Wynik(konto.id, "")


def _zly_drugi(
    conn: konta.Polaczenie,
    *,
    konto: konta.Konto,
    klient: Klient,
    teraz: datetime,
) -> Wynik:
    """Zły drugi składnik po poprawnym haśle: liczy się do blokady, a blokada zapada po kilku złych."""
    bledy = konto.bledy_drugiego + 1
    zablokowane_do: str | None = None
    wynik = "odmowa"
    powod = "zle_drugi_skladnik"
    if bledy >= polityka.BLEDY_DRUGIEGO_DO_BLOKADY:
        zablokowane_do = chwila_utc(teraz + polityka.CZAS_BLOKADY)
        bledy = 0
        wynik = "blokada"
        powod = "blokada"
    konta.ustaw_blokade(conn, konto.id, zablokowane_do=zablokowane_do, bledy=bledy)
    _wpis(conn, teraz=teraz, login=konto.login, klient=klient, etap="drugi_skladnik", wynik=wynik, powod=powod)
    return Wynik(None, "blokada" if wynik == "blokada" else "zle_drugi")


def _sukces(conn: konta.Polaczenie, *, konto: konta.Konto, klient: Klient, teraz: datetime, powod: str) -> Wynik:
    konta.ustaw_blokade(conn, konto.id, zablokowane_do=None, bledy=0)
    _wpis(conn, teraz=teraz, login=konto.login, klient=klient, etap="drugi_skladnik", wynik="sukces", powod=powod)
    return Wynik(konto.id, "")


def _blokada_trwa(
    conn: konta.Polaczenie, *, konto: konta.Konto, klient: Klient, teraz: datetime
) -> Wynik | None:
    if not _zablokowane(konto, teraz):
        return None
    _wpis(conn, teraz=teraz, login=konto.login, klient=klient, etap="drugi_skladnik", wynik="blokada", powod="blokada")
    return Wynik(None, "blokada")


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
    blokada = _blokada_trwa(conn, konto=konto, klient=klient, teraz=teraz)
    if blokada is not None:
        return blokada
    skladnik = konta.drugi_skladnik_totp(conn, konto.id)
    if skladnik is None:
        return Wynik(None, "brak_skladnika")
    dane = _dane_skladnika(skladnik.dane)
    sekret = totp.odszyfruj(klucz_totp, konto.id, dane)
    ostatni_krok = dane.get("ostatni_krok")
    if not isinstance(ostatni_krok, int):
        raise ValueError("Składnik TOTP nie ma numeru ostatniego kroku.")
    nowy_krok = totp.krok(sekret, kod, teraz, ostatni_krok=ostatni_krok)
    if nowy_krok is None:
        return _zly_drugi(conn, konto=konto, klient=klient, teraz=teraz)
    konta.ustaw_dane_skladnika(conn, skladnik.id, {**dane, "ostatni_krok": nowy_krok})
    return _sukces(conn, konto=konto, klient=klient, teraz=teraz, powod="")


def sprawdz_kod_zapasowy(
    conn: konta.Polaczenie,
    *,
    konto: konta.Konto,
    kod: str,
    klient: Klient,
    teraz: datetime,
) -> Wynik:
    """Kod zapasowy działa raz. Zużycie jest atomowe (`kody.zuzyj_kod`), więc drugie użycie się nie uda."""
    blokada = _blokada_trwa(conn, konto=konto, klient=klient, teraz=teraz)
    if blokada is not None:
        return blokada
    if kody.zuzyj_kod(conn, konto.id, kod, teraz=teraz):
        return _sukces(conn, konto=konto, klient=klient, teraz=teraz, powod="kod_zapasowy")
    return _zly_drugi(conn, konto=konto, klient=klient, teraz=teraz)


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
    """Podpis passkey. Składnik wskazuje identyfikator z odpowiedzi; nowy licznik zapisuje się od razu."""
    blokada = _blokada_trwa(conn, konto=konto, klient=klient, teraz=teraz)
    if blokada is not None:
        return blokada
    wiersze = [w for w in konta.drugie_skladniki(conn, konto.id) if w.rodzaj == passkey.RODZAJ]
    try:
        identyfikator = passkey.identyfikator_odpowiedzi(odpowiedz)
        wybrany = next(w for w in wiersze if passkey.z_danych(_dane_skladnika(w.dane)).identyfikator == identyfikator)
        skladnik = passkey.z_danych(_dane_skladnika(wybrany.dane))
        licznik = passkey.zweryfikuj_logowanie(
            odpowiedz, wyzwanie=wyzwanie, rp_id=rp_id, origin=origin, skladnik=skladnik
        )
    except (Odmowa, StopIteration):
        return _zly_drugi(conn, konto=konto, klient=klient, teraz=teraz)
    nowy = passkey.SkladnikPasskey(identyfikator=skladnik.identyfikator, klucz=skladnik.klucz, licznik=licznik)
    konta.ustaw_dane_skladnika(conn, wybrany.id, nowy.dane())
    return _sukces(conn, konto=konto, klient=klient, teraz=teraz, powod="")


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
