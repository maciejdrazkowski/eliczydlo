"""Czynności na koncie strony wołane z wiersza poleceń na serwerze.

`eliczydlo web konto-zaloz`, `konto-odblokuj`, `konto-resetuj-2fa` i
`konto-zmien-haslo` wołają te funkcje; strona nie ma formularza
zakładania konta, zmiany hasła ani odzyskiwania przez e-mail. Każda czynność zostawia wpis w dzienniku
logowań (`etap = 'serwis'`, adres `cli`).

Jednorazowy link rejestracji drugiego składnika: losowy token (256 bitów)
w adresie, w `web.db` tylko jego SHA-256 (wiersz poleceń nie ma klucza
sesji strony, a token o tej entropii nie potrzebuje klucza), ważny 15 min
(`polityka.WAZNOSC_LINKU_REJESTRACJI`), zużywany przy pierwszym użyciu
razem z hasłem konta.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from eliczydlo.bledy import KontoError, NieprawidloweDaneError
from eliczydlo.konta import magazyn
from eliczydlo.web.auth import haslo as auth_haslo
from eliczydlo.web.auth import polityka

if TYPE_CHECKING:
    import sqlite3

_LOGIN = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
ADRES_CLI = "cli"


def sprawdz_login(login: str) -> str:
    if not _LOGIN.fullmatch(login):
        raise KontoError(
            "Login: małe litery, cyfry, kropka, myślnik, podkreślnik; 1–64 znaki, "
            "na początku litera albo cyfra.", kod="konto.login"
        )
    return login


def skrot_linku(token: str) -> str:
    return hashlib.sha256(b"link-rejestracji:" + token.encode("utf-8")).hexdigest()


def adres_linku(origin: str, token: str) -> str:
    return f"{origin}/logowanie/link/{token}"


@dataclass(frozen=True)
class Link:
    token: str
    wygasa: datetime


def _nowy_link(conn: sqlite3.Connection, konto_id: int, *, teraz: datetime) -> Link:
    token = secrets.token_urlsafe(32)
    wygasa = teraz + polityka.WAZNOSC_LINKU_REJESTRACJI
    magazyn.zapisz_link_rejestracji(conn, konto_id, skrot_linku(token), wygasa=wygasa)
    return Link(token=token, wygasa=wygasa)


def _serwis(conn: sqlite3.Connection, login: str, powod: str, *, teraz: datetime) -> None:
    magazyn.zapisz_logowanie(
        conn,
        teraz=teraz,
        login=login,
        adres=ADRES_CLI,
        klucz_adresu="",
        etap="serwis",
        wynik="sukces",
        powod=powod,
    )


def _konto(conn: sqlite3.Connection, login: str) -> magazyn.Konto:
    konto = magazyn.konto_po_loginie(conn, login)
    if konto is None:
        raise KontoError(f"Nie ma konta {login!r}.", kod="konto.nie_istnieje")
    return konto


def zaloz(conn: sqlite3.Connection, login: str, haslo: str, *, teraz: datetime) -> Link:
    """Konto z hasłem, bez drugiego składnika, i link do jego rejestracji.
    Samo hasło nie loguje (strona odmawia kontu bez drugiego składnika)."""
    sprawdz_login(login)
    try:
        auth_haslo.sprawdz_sile(haslo)
    except NieprawidloweDaneError as blad:
        raise KontoError(str(blad), kod="konto.haslo") from blad
    if magazyn.konto_po_loginie(conn, login) is not None:
        raise KontoError(
            f"Konto {login!r} już istnieje. Nowy drugi składnik: `eliczydlo web konto-resetuj-2fa`.", kod="konto.juz_istnieje"
        )
    konto_id = magazyn.zaloz_konto(conn, login, auth_haslo.skrot(haslo), teraz=teraz)
    link = _nowy_link(conn, konto_id, teraz=teraz)
    _serwis(conn, login, "konto-zaloz", teraz=teraz)
    return link


def odblokuj(conn: sqlite3.Connection, login: str, *, teraz: datetime) -> datetime | None:
    """Zdejmuje twardą blokadę i zeruje licznik złych drugich składników.
    Zwraca, do kiedy konto było zablokowane (`None`: nie było)."""
    konto = _konto(conn, login)
    magazyn.odblokuj_konto(conn, konto.id)
    _serwis(conn, login, "konto-odblokuj", teraz=teraz)
    if konto.zablokowane_do is not None and konto.zablokowane_do > teraz:
        return konto.zablokowane_do
    return None


def zmien_haslo(conn: sqlite3.Connection, login: str, haslo: str, *, teraz: datetime) -> int:
    """Nowe hasło konta (te same zasady co przy zakładaniu). Wszystkie sesje
    konta i niezużyte linki rejestracji przestają działać — kto znał stare
    hasło, nie zostaje zalogowany ani nie dokończy rejestracji. Drugie
    składniki, kody zapasowe i blokada zostają. Zwraca liczbę usuniętych
    sesji."""
    konto = _konto(conn, login)
    try:
        auth_haslo.sprawdz_sile(haslo)
    except NieprawidloweDaneError as blad:
        raise KontoError(str(blad), kod="konto.haslo") from blad
    skrot = auth_haslo.skrot(haslo)
    with magazyn.jednostka(conn):
        usuniete = magazyn.zmien_haslo(conn, konto.id, skrot)
        _serwis(conn, login, f"konto-zmien-haslo: usunięto sesji {usuniete}", teraz=teraz)
    return usuniete


@dataclass(frozen=True)
class WynikResetu:
    usuniete_skladniki: int
    link: Link


def resetuj_2fa(conn: sqlite3.Connection, login: str, *, teraz: datetime) -> WynikResetu:
    """Usuwa wszystkie drugie składniki, kody zapasowe, linki i sesje konta,
    zdejmuje blokadę i wydaje nowy link rejestracji (utrata telefonu)."""
    konto = _konto(conn, login)
    with magazyn.jednostka(conn):
        usuniete = magazyn.usun_drugie_skladniki(conn, konto.id)
        magazyn.odblokuj_konto(conn, konto.id)
        link = _nowy_link(conn, konto.id, teraz=teraz)
        _serwis(conn, login, f"konto-resetuj-2fa: usunięto składników {usuniete}", teraz=teraz)
    return WynikResetu(usuniete_skladniki=usuniete, link=link)
