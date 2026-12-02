"""Pomocnicze stałe i funkcje testów strony (fikstury: `conftest.py`)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pyotp

from eliczydlo.konta import magazyn
from eliczydlo.web.auth import konto as auth_konto
from eliczydlo.web.auth import totp

KLUCZ_TOTP = bytes(range(32))
KLUCZ_SESJI = bytes(range(32, 64))
ADRES = "203.0.113.5"
LOGIN = "wlasciciel"
HASLO = "bardzo-dlugie-haslo-testowe"
SEKRET_TOTP = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"

SEKCJA_WEB = b'\n[web]\nbaza_kont = "dane/web.db"\nrp_id = "testserver"\norigin = "https://testserver"\n'


class SiecZablokowanaWebError(RuntimeError):
    """Próba połączenia sieciowego w teście strony (`conftest._zablokuj_gniazda`)."""


class Zegar:
    """Przesuwany zegar strony (bezczynność, 12 h, blokada, ważność linku)."""

    def __init__(self) -> None:
        self.teraz = datetime(2026, 10, 1, 10, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.teraz

    def przesun(self, **kwargs: float) -> None:
        self.teraz += timedelta(**kwargs)


@dataclass
class Konto:
    id: int
    link: str


def zaloz_konto(web_db: Any, zegar: Zegar, *, z_totp: bool = True) -> Konto:
    link = auth_konto.zaloz(web_db, LOGIN, HASLO, teraz=zegar())
    konto = magazyn.konto_po_loginie(web_db, LOGIN)
    assert konto is not None
    if z_totp:
        magazyn.dodaj_drugi_skladnik(
            web_db, konto.id, "totp", totp.zaszyfruj(KLUCZ_TOTP, konto.id, SEKRET_TOTP), teraz=zegar()
        )
    return Konto(id=konto.id, link=link.token)


def kod_totp(zegar: Zegar, sekret: str = SEKRET_TOTP) -> str:
    return pyotp.TOTP(sekret).at(zegar())


def csrf_z_strony(html: str) -> str:
    trafienie = re.search(r'<meta name="csrf-token" content="([^"]*)"', html)
    assert trafienie, "strona bez <meta name=csrf-token>"
    return trafienie.group(1)


def zaloguj_haslem(klient: Any, *, login: str = LOGIN, haslo: str = HASLO, adres: str = ADRES) -> Any:
    strona = klient.get("/logowanie")
    csrf = csrf_z_strony(strona.text)
    return klient.post(
        "/logowanie",
        data={"login": login, "haslo": haslo, "csrf": csrf},
        headers={"X-Real-IP": adres},
    )


def podaj_kod(klient: Any, kod: str, *, adres: str = ADRES) -> Any:
    strona = klient.get("/logowanie/drugi-skladnik")
    csrf = csrf_z_strony(strona.text)
    return klient.post(
        "/logowanie/drugi-skladnik", data={"kod": kod, "csrf": csrf}, headers={"X-Real-IP": adres}
    )


def zaloguj(klient: Any, zegar: Zegar) -> str:
    """Pełne logowanie hasłem i TOTP; zwraca token CSRF zalogowanej sesji."""
    odp = zaloguj_haslem(klient)
    assert odp.status_code == 303, odp.text
    odp = podaj_kod(klient, kod_totp(zegar))
    assert odp.status_code == 303 and odp.headers["location"] == "/", odp.text
    pulpit = klient.get("/")
    assert pulpit.status_code == 200, pulpit.text
    return csrf_z_strony(pulpit.text)
