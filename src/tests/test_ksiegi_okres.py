"""Okres obrotowy jest PARĄ DAT, a nie rokiem jako liczbą.

Test broni jednej konsekwencji, która kosztuje migrację, jeżeli ktoś ją
kiedyś „uprości": okres dłuższy niż dwanaście miesięcy ma przejść bez
oporu, bo pierwszy rok obrotowy spółki rozpoczętej w drugiej połowie
roku kalendarzowego wolno połączyć z rokiem następnym.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.ksiegi import model


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "ksiegi.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_okres_dluzszy_niz_rok_przechodzi(conn: sqlite3.Connection):
    """Pierwszy okres spółki: 14.07.2026 – 31.12.2027, czyli 536 dni."""
    okres_id = model.otworz_okres(
        conn,
        nazwa="pierwszy (14.07.2026–31.12.2027)",
        data_od=date(2026, 7, 14),
        data_do=date(2027, 12, 31),
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 7, 14))
    okres = model.okres_dla_daty(conn, date(2027, 6, 1))
    assert okres is not None
    assert okres.id == okres_id
    assert (okres.data_do - okres.data_od).days + 1 == 536


def test_okres_nie_moze_konczyc_sie_przed_poczatkiem(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        model.otworz_okres(
            conn, nazwa="wsteczny", data_od=date(2027, 5, 1), data_do=date(2027, 1, 1)
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 5, 1))
    assert model.okresy(conn) == []


def test_dwa_okresy_nie_moga_nachodzic(conn: sqlite3.Connection):
    """Dwa okresy obowiązujące tego samego dnia znaczą dwa różne bilanse
    za ten sam dzień — odmawia wyzwalacz, nie kod."""
    model.otworz_okres(
        conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    with pytest.raises(sqlite3.IntegrityError, match="nachodzi"):
        model.otworz_okres(
            conn, nazwa="2027b", data_od=date(2027, 12, 31), data_do=date(2028, 6, 30)
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 12, 31))
    assert [o.nazwa for o in model.okresy(conn)] == ["2027"]


def test_okresy_stykajace_sie_dzien_po_dniu_przechodza(conn: sqlite3.Connection):
    """Granica jest WŁĄCZNA po obu stronach, więc 31.12 i 1.01 to jeszcze
    nie nachodzenie — gdyby było, żaden kolejny rok obrotowy by nie
    wszedł."""
    model.otworz_okres(
        conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    model.otworz_okres(
        conn, nazwa="2028", data_od=date(2028, 1, 1), data_do=date(2028, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2028, 1, 1))
    assert [o.nazwa for o in model.okresy(conn)] == ["2027", "2028"]


def test_brak_okresu_dla_daty_konczy_sie_odmowa_a_nie_domyslnym_rokiem(
    conn: sqlite3.Connection,
):
    """zasada programu: brak okresu to odmowa, nie okres policzony z daty.

    Gdyby program dobudował okres „rok kalendarzowy tej daty", odebrałby
    właścicielowi decyzję, której nie da się cofnąć bez przeliczenia
    sprawozdania."""
    with pytest.raises(KsiegiError) as exc:
        model.wymagaj_okres_otwarty(conn, date(2027, 3, 1))
    assert exc.value.kod == "ksiegi.okres_nieznany"


def test_zamkniety_okres_nie_przyjmuje_ksiegowan(conn: sqlite3.Connection):
    model.otworz_okres(
        conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
    with pytest.raises(KsiegiError) as exc:
        model.wymagaj_okres_otwarty(conn, date(2027, 3, 1))
    assert exc.value.kod == "ksiegi.okres_zamkniety"
