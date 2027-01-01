"""Zapis obliczeń: grosze tylko z wyników w złotych, ślad bez zaokrąglenia, przeniesione bez śladu."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.obliczenie import (
    KwotaZapisana,
    kwoty_obliczenia,
    wczytaj_obliczenie,
    zapisz_obliczenie,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie

TERAZ = datetime(2027, 2, 1, 9, 30, tzinfo=UTC)
OKRES = Okres.miesiac(2027, 1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza.otworz(tmp_path / "firma.db")
    baza.migruj(polaczenie, teraz=TERAZ)
    yield polaczenie
    polaczenie.close()


def _kwota(klucz: str, wartosc: str, jednostka: Jednostka = Jednostka.ZL) -> Kwota:
    return Kwota(
        klucz=klucz,
        nazwa=f"Kwota {klucz}",
        wartosc=Decimal(wartosc),
        jednostka=jednostka,
        wzor="",
        skladniki=(),
        przepisy=(),
        zaokraglenie=None,
    )


def test_wynik_200_zl_daje_jeden_wiersz_20000_gr(conn: sqlite3.Connection) -> None:
    o = Obliczenie(
        regula="test.podatek:oblicz",
        dzien=date(2027, 1, 31),
        kwoty=(_kwota("podatek", "200.00"),),
        ustalenia=(),
        wyniki=("podatek",),
    )

    obliczenie_id = zapisz_obliczenie(conn, o, rodzaj="pit", okres=OKRES, teraz=TERAZ)

    wiersze = conn.execute(
        "SELECT klucz, kwota_gr FROM obliczenie_kwota WHERE obliczenie_id = ?",
        (obliczenie_id,),
    ).fetchall()
    assert wiersze == [("podatek", 20000)]


def test_wczytaj_oddaje_obiekt_rowny_zapisanemu(conn: sqlite3.Connection) -> None:
    o = Obliczenie(
        regula="test.podatek:oblicz",
        dzien=date(2027, 1, 31),
        kwoty=(_kwota("podatek", "200.00"),),
        ustalenia=(
            Ustalenie(
                klucz="termin",
                nazwa="Termin wpłaty",
                wartosc=date(2027, 2, 20),
                opis="Dzień ustawowy",
                przepisy=(),
            ),
        ),
        wyniki=("podatek",),
    )
    obliczenie_id = zapisz_obliczenie(conn, o, rodzaj="pit", okres=OKRES, teraz=TERAZ)

    assert wczytaj_obliczenie(conn, obliczenie_id) == o


def test_przeniesione_oddaje_none_i_kwote(conn: sqlite3.Connection) -> None:
    kursor = conn.execute(
        'INSERT INTO obliczenie_zapisane (rodzaj, od, "do", pochodzenie, slad_json, utworzono) '
        "VALUES ('pit', '2027-01-01', '2027-01-31', 'przeniesione', NULL, '2027-02-01T08:30:00.000Z')"
    )
    obliczenie_id = kursor.lastrowid
    assert obliczenie_id is not None
    conn.execute(
        "INSERT INTO obliczenie_kwota (obliczenie_id, klucz, nazwa, kwota_gr, utworzono) "
        "VALUES (?, 'podatek', 'Podatek', 12345, '2027-02-01T08:30:00.000Z')",
        (obliczenie_id,),
    )

    assert wczytaj_obliczenie(conn, obliczenie_id) is None
    assert kwoty_obliczenia(conn, obliczenie_id) == (
        KwotaZapisana(klucz="podatek", nazwa="Podatek", kwota=Decimal("123.45")),
    )


def test_do_bazy_idzie_tylko_wynik_w_zl_a_slad_zostaje_bez_zaokraglenia(
    conn: sqlite3.Connection,
) -> None:
    o = Obliczenie(
        regula="test.podatek:oblicz",
        dzien=date(2027, 1, 31),
        kwoty=(
            _kwota("podatek", "200.00"),
            _kwota("podstawa", "42.585"),
            _kwota("waluta", "10", Jednostka.EUR),
        ),
        ustalenia=(),
        wyniki=("podatek", "waluta"),
    )
    obliczenie_id = zapisz_obliczenie(conn, o, rodzaj="pit", okres=OKRES, teraz=TERAZ)

    wiersze = conn.execute(
        "SELECT klucz FROM obliczenie_kwota WHERE obliczenie_id = ?",
        (obliczenie_id,),
    ).fetchall()
    assert wiersze == [("podatek",)]
    wczytane = wczytaj_obliczenie(conn, obliczenie_id)
    assert wczytane is not None
    assert wczytane.kwota("podstawa").wartosc == Decimal("42.585")


def test_ulamek_grosza_to_blad_programu_i_nic_sie_nie_zapisuje(
    conn: sqlite3.Connection,
) -> None:
    o = Obliczenie(
        regula="test.podatek:oblicz",
        dzien=date(2027, 1, 31),
        kwoty=(_kwota("podatek", "200.005"),),
        ustalenia=(),
        wyniki=("podatek",),
    )

    with pytest.raises(ValueError):
        zapisz_obliczenie(conn, o, rodzaj="pit", okres=OKRES, teraz=TERAZ)

    naglowki = conn.execute("SELECT COUNT(*) FROM obliczenie_zapisane").fetchone()
    assert naglowki == (0,)


def test_brak_obliczenia_to_blad_programu(conn: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        wczytaj_obliczenie(conn, 999)
    with pytest.raises(KeyError):
        kwoty_obliczenia(conn, 999)
