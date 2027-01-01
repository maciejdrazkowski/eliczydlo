"""Brak cech i nazwy firmy w bazie: odmowa, a nie wartość domyślna."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.odmowa import Odmowa

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
OD = "2026-01-01"
UTWORZONO = "2026-01-01T00:00:00.000Z"
DZIEN = date(2027, 3, 1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza.otworz(tmp_path / "firma.db")
    baza.migruj(polaczenie, teraz=TERAZ)
    yield polaczenie
    polaczenie.close()


def _podmiot(conn: sqlite3.Connection, *, z_nazwa: bool = True) -> None:
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234563218', ?, ?)",
        (OD, UTWORZONO),
    )
    if z_nazwa:
        conn.execute(
            "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
            ("Firma testowa", OD, UTWORZONO),
        )


def _forma(conn: sqlite3.Connection, forma: str, ksiega: str) -> None:
    conn.execute(
        "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES (?, ?, ?, ?)",
        (forma, ksiega, OD, UTWORZONO),
    )


def _vat(conn: sqlite3.Connection, status: str, od: str = OD, do: str | None = None) -> None:
    conn.execute(
        'INSERT INTO profil_vat (status, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        (status, od, do, UTWORZONO),
    )


def _pit(conn: sqlite3.Connection, forma: str) -> None:
    conn.execute(
        "INSERT INTO profil_pit (forma, od, utworzono) VALUES (?, ?, ?)",
        (forma, OD, UTWORZONO),
    )


def test_jdg_bez_profilu_pit_daje_brak_cech_na_dzien(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    _forma(conn, "JDG", "KPIR")
    _vat(conn, "czynny")

    firma = wczytaj_firme(conn)
    with pytest.raises(Odmowa) as blad:
        firma.na_dzien(DZIEN)

    assert blad.value.kod == "firma.brak_cech"
    assert "01.03.2027" in blad.value.komunikat


def test_spolka_zoo_bez_profilu_cit_daje_brak_cech_na_dzien(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    _forma(conn, "SPOLKA_ZOO", "KSIEGI_RACHUNKOWE")
    _vat(conn, "czynny")

    with pytest.raises(Odmowa) as blad:
        wczytaj_firme(conn).na_dzien(DZIEN)

    assert blad.value.kod == "firma.brak_cech"


def test_brak_formy_daje_brak_cech_na_dzien(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    _pit(conn, "SKALA")
    _vat(conn, "czynny")

    with pytest.raises(Odmowa) as blad:
        wczytaj_firme(conn).na_dzien(DZIEN)

    assert blad.value.kod == "firma.brak_cech"


def test_brak_profilu_vat_nie_zgaduje_statusu(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    _forma(conn, "JDG", "KPIR")
    _pit(conn, "SKALA")

    with pytest.raises(Odmowa) as blad:
        wczytaj_firme(conn).na_dzien(DZIEN)

    assert blad.value.kod == "firma.brak_cech"


def test_luka_w_srodku_okresu_daje_brak_cech_tylko_w_luce(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    _forma(conn, "JDG", "KPIR")
    _pit(conn, "SKALA")
    _vat(conn, "czynny", OD, "2026-06-30")
    _vat(conn, "czynny", "2026-08-01", None)

    firma = wczytaj_firme(conn)
    with pytest.raises(Odmowa) as blad:
        firma.na_dzien(date(2026, 7, 15))

    assert blad.value.kod == "firma.brak_cech"
    assert "15.07.2026" in blad.value.komunikat
    assert firma.na_dzien(DZIEN).vat is StatusVat.CZYNNY


def test_brak_nazwy_firmy_to_odmowa_przy_wczytaniu(conn: sqlite3.Connection) -> None:
    _podmiot(conn, z_nazwa=False)
    _forma(conn, "JDG", "KPIR")
    _pit(conn, "SKALA")
    _vat(conn, "czynny")

    with pytest.raises(Odmowa) as blad:
        wczytaj_firme(conn)

    assert blad.value.kod == "firma.brak_nazwy"
