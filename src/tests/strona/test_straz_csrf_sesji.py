"""Token CSRF zalogowanej sesji sprawdza straż `straz_csrf`: token z chwili założenia przechodzi przed wyborem firmy,
po wyborze firmy dostaje nowy token, a stary i obcy są odrzucane.

Dane są fikcyjne. Baza kont leży w katalogu tymczasowym.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest
from starlette.requests import Request

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.logowanie import haslo, sesje
from eliczydlo.strona.straze import Tozsamosc, straz_csrf

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LOGIN = "jan.kowalski"
HASLO = "Fikcyjne-haslo-2027"
KLUCZ_SESJI = bytes(range(32, 64))


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = konta.otworz(tmp_path / "web.db")
    yield conn
    conn.close()


def _zadanie(podany: str, tozsamosc: Tozsamosc) -> Request:
    # Formularz wysłany na zwykłą trasę, nie na trasę logowania, więc obowiązuje token sesji
    tresc = urlencode({"csrf": podany}).encode("ascii")
    wyslano = False

    async def odbierz() -> dict[str, object]:
        nonlocal wyslano
        if wyslano:
            return {"type": "http.disconnect"}
        wyslano = True
        return {"type": "http.request", "body": tresc, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/op/rdzen/kopia_zrob",
        "query_string": b"",
        "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        "scheme": "http",
        "server": ("testserver", 80),
    }
    zadanie = Request(scope, odbierz)
    zadanie.state.tozsamosc = tozsamosc
    return zadanie


def _przejdz_straz(podany: str, tozsamosc: Tozsamosc) -> None:
    asyncio.run(straz_csrf(_zadanie(podany, tozsamosc)))


def _sesja(baza: sqlite3.Connection, csrf: str) -> tuple[konta.Sesja, str]:
    konto = konta.konto_po_loginie(baza, LOGIN)
    assert konto is not None
    token = sesje.zaloz(
        baza,
        KLUCZ_SESJI,
        konto_id=konto.id,
        stan="zalogowana",
        entity_id="",
        csrf=csrf,
        teraz=T0,
        wygasa=T0 + timedelta(hours=12),
    )
    sesja, _ = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0, stan="zalogowana")
    assert sesja is not None
    return sesja, token


def _konto(baza: sqlite3.Connection) -> None:
    konta.zaloz_konto(baza, LOGIN, haslo.skrot(HASLO), teraz=T0)


def test_csrf_z_zalozenia_sesji_przechodzi_przed_wyborem_firmy(baza: sqlite3.Connection) -> None:
    _konto(baza)
    sesja, _ = _sesja(baza, sesje.nowy_csrf())
    # Formularz wyboru firmy idzie z tym tokenem, więc musi przejść przed wyborem
    _przejdz_straz(sesja.csrf, Tozsamosc(osoba=LOGIN, firma_id="", csrf=sesja.csrf))


def test_po_wyborze_firmy_stary_csrf_odrzucony_nowy_przyjety(baza: sqlite3.Connection) -> None:
    _konto(baza)
    sesja, token = _sesja(baza, sesje.nowy_csrf())
    stary = sesja.csrf
    nowy = sesje.ustaw_firme(baza, KLUCZ_SESJI, token, "firma-1")
    sesja, _ = sesje.znajdz(baza, KLUCZ_SESJI, token, teraz=T0, stan="zalogowana")
    assert sesja is not None
    assert sesja.csrf == nowy

    with pytest.raises(Odmowa) as blad:
        _przejdz_straz(stary, Tozsamosc(osoba=LOGIN, firma_id="firma-1", csrf=sesja.csrf))
    assert blad.value.kod == "strona.zly_csrf"
    _przejdz_straz(nowy, Tozsamosc(osoba=LOGIN, firma_id="firma-1", csrf=sesja.csrf))


def test_obcy_csrf_odrzucony(baza: sqlite3.Connection) -> None:
    _konto(baza)
    sesja, _ = _sesja(baza, sesje.nowy_csrf())
    with pytest.raises(Odmowa):
        _przejdz_straz(sesje.nowy_csrf(), Tozsamosc(osoba=LOGIN, firma_id="", csrf=sesja.csrf))
    with pytest.raises(Odmowa):
        _przejdz_straz("", Tozsamosc(osoba=LOGIN, firma_id="", csrf=sesja.csrf))
