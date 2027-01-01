"""Czynności na koncie strony wołane z wiersza poleceń na serwerze.

`eliczydlo strona konto-zaloz|konto-odblokuj|konto-resetuj-2fa|konto-zmien-haslo LOGIN --config PLIK`
wołają te funkcje. Strona nie ma formularza zakładania konta, zmiany hasła ani
odzyskiwania przez e-mail. Każda czynność zostawia wpis w dzienniku logowań
(`etap = 'serwis'`, adres `cli`), a wpis nie zawiera hasła ani kodu.

Jednorazowy link rejestracji drugiego składnika: losowy token (256 bitów) w
adresie, w bazie tylko jego SHA-256. Wiersz poleceń nie ma klucza sesji strony,
a token o tej entropii go nie potrzebuje. Link wygasa po 15 min i zużywa się
przy pierwszym użyciu razem z hasłem konta.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.strona.logowanie import haslo as hasla

WAZNOSC_LINKU_REJESTRACJI = timedelta(minutes=15)
ADRES_CLI = "cli"
_LOGIN = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")


@dataclass(frozen=True, slots=True)
class Link:
    token: str
    wygasa: datetime


@dataclass(frozen=True, slots=True)
class WynikResetu:
    usuniete_skladniki: int
    link: Link


def sprawdz_login(login: str) -> str:
    if not _LOGIN.fullmatch(login):
        raise Odmowa(
            kod="konto.login",
            komunikat=(
                "Login: małe litery, cyfry, kropka, myślnik, podkreślnik; od 1 do 64 znaków, "
                "na początku litera albo cyfra."
            ),
            co_dalej="Podaj login w tej postaci.",
        )
    return login


def skrot_linku(token: str) -> str:
    return hashlib.sha256(b"link-rejestracji:" + token.encode("utf-8")).hexdigest()


def adres_linku(origin: str, token: str) -> str:
    return f"{origin}/logowanie/link/{token}"


def _nowy_link(conn: konta.Polaczenie, konto_id: int, *, teraz: datetime) -> Link:
    token = secrets.token_urlsafe(32)
    wygasa = teraz + WAZNOSC_LINKU_REJESTRACJI
    konta.zapisz_link_rejestracji(conn, konto_id, skrot_linku(token), wygasa=wygasa)
    return Link(token=token, wygasa=wygasa)


def _zablokowane_do(konto: konta.Konto) -> datetime | None:
    """Baza trzyma chwilę blokady jako tekst w formacie chwili zapisu, więc zamieniamy go na datę ze strefą."""
    if konto.zablokowane_do is None:
        return None
    return datetime.strptime(konto.zablokowane_do, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def _serwis(conn: konta.Polaczenie, login: str, powod: str, *, teraz: datetime) -> None:
    konta.zapisz_logowanie(
        conn,
        teraz=teraz,
        login=login,
        adres=ADRES_CLI,
        klucz_adresu="",
        etap="serwis",
        wynik="sukces",
        powod=powod,
    )


def _konto(conn: konta.Polaczenie, login: str) -> konta.Konto:
    konto = konta.konto_po_loginie(conn, login)
    if konto is None:
        raise Odmowa(
            kod="konto.nie_istnieje",
            komunikat=f"Nie ma konta {login!r}.",
            co_dalej="Sprawdź login, bo konta rozróżnia się po nazwie.",
        )
    return konto


def zaloz(conn: konta.Polaczenie, login: str, haslo: str, *, teraz: datetime) -> Link:
    """Konto z hasłem, bez drugiego składnika, i link do jego rejestracji.
    Samo hasło nie loguje, strona odmawia kontu bez drugiego składnika."""
    sprawdz_login(login)
    hasla.sprawdz_sile(haslo)
    with transakcja(conn):
        if konta.konto_po_loginie(conn, login) is not None:
            raise Odmowa(
                kod="konto.juz_istnieje",
                komunikat=f"Konto {login!r} już istnieje.",
                co_dalej="Nowy drugi składnik zakłada `eliczydlo strona konto-resetuj-2fa LOGIN --config PLIK`.",
            )
        konto_id = konta.zaloz_konto(conn, login, hasla.skrot(haslo), teraz=teraz)
        link = _nowy_link(conn, konto_id, teraz=teraz)
        _serwis(conn, login, "konto-zaloz", teraz=teraz)
    return link


def odblokuj(conn: konta.Polaczenie, login: str, *, teraz: datetime) -> datetime | None:
    """Zdejmuje twardą blokadę, zeruje licznik złych drugich składników i zamyka sesje konta.
    Zwraca, do kiedy konto było zablokowane (`None`: nie było)."""
    with transakcja(conn):
        konto = _konto(conn, login)
        usuniete = konta.odblokuj_konto(conn, konto.id)
        _serwis(conn, login, f"konto-odblokuj: usunięto sesji {usuniete}", teraz=teraz)
    do_kiedy = _zablokowane_do(konto)
    if do_kiedy is not None and do_kiedy > teraz:
        return do_kiedy
    return None


def zmien_haslo(conn: konta.Polaczenie, login: str, haslo: str, *, teraz: datetime) -> int:
    """Nowe hasło konta (te same zasady co przy zakładaniu). Sesje konta i
    niezużyte linki rejestracji przestają działać. Drugie składniki, kody
    zapasowe i blokada zostają. Zwraca liczbę usuniętych sesji."""
    konto = _konto(conn, login)
    hasla.sprawdz_sile(haslo)
    with transakcja(conn):
        usuniete = konta.zmien_haslo(conn, konto.id, hasla.skrot(haslo))
        _serwis(conn, login, f"konto-zmien-haslo: usunięto sesji {usuniete}", teraz=teraz)
    return usuniete


def resetuj_2fa(conn: konta.Polaczenie, login: str, *, teraz: datetime) -> WynikResetu:
    """Usuwa wszystkie drugie składniki, kody zapasowe, linki i sesje konta,
    zdejmuje blokadę i wydaje nowy link rejestracji (utrata telefonu)."""
    with transakcja(conn):
        konto = _konto(conn, login)
        usuniete = konta.usun_drugie_skladniki(conn, konto.id)
        konta.odblokuj_konto(conn, konto.id)
        link = _nowy_link(conn, konto.id, teraz=teraz)
        _serwis(conn, login, f"konto-resetuj-2fa: usunięto składników {usuniete}", teraz=teraz)
    return WynikResetu(usuniete_skladniki=usuniete, link=link)
