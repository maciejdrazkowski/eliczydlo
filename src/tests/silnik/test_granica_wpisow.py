"""Granica dziennika: numer wpisu sprzed bloku, dziedziczony przez blok zagnieżdżony i znikający po zakończeniu."""

import sqlite3
from collections.abc import Iterator

import pytest

from eliczydlo.silnik.transakcja import BladTransakcji, granica_wpisow, transakcja


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    polaczenie = sqlite3.connect(":memory:", isolation_level=None)
    polaczenie.execute("CREATE TABLE dziennik_zdarzen (id INTEGER PRIMARY KEY AUTOINCREMENT, x TEXT NOT NULL)")
    yield polaczenie
    polaczenie.close()


def _wpis(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO dziennik_zdarzen (x) VALUES ('w')")


def test_granica_to_najwyzszy_wpis_sprzed_bloku_a_nowy_wpis_jest_powyzej(conn: sqlite3.Connection) -> None:
    _wpis(conn)
    _wpis(conn)
    with transakcja(conn):
        assert granica_wpisow(conn) == 2
        _wpis(conn)
        # Granica nie rośnie z wpisami bloku, bo to punkt startu, a nie bieżący stan dziennika.
        assert granica_wpisow(conn) == 2
        assert conn.execute("SELECT MAX(id) FROM dziennik_zdarzen").fetchone() == (3,)


def test_blok_zagniezdzony_dziedziczy_granice_zewnetrznego(conn: sqlite3.Connection) -> None:
    _wpis(conn)
    with transakcja(conn):
        with transakcja(conn):
            _wpis(conn)
            assert granica_wpisow(conn) == 1
        assert granica_wpisow(conn) == 1


def test_wycofany_blok_zagniezdzony_nie_zmienia_granicy(conn: sqlite3.Connection) -> None:
    _wpis(conn)
    with transakcja(conn):
        with pytest.raises(ValueError):
            with transakcja(conn):
                _wpis(conn)
                raise ValueError("awaria w bloku wewnętrznym")
        assert granica_wpisow(conn) == 1


def test_baza_bez_tabeli_dziennika_ma_granice_zero() -> None:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        with transakcja(conn):
            assert granica_wpisow(conn) == 0
    finally:
        conn.close()


def test_granica_poza_blokiem_odmawia_po_zatwierdzeniu_i_wycofaniu(conn: sqlite3.Connection) -> None:
    with transakcja(conn):
        assert granica_wpisow(conn) == 0
    with pytest.raises(BladTransakcji):
        granica_wpisow(conn)
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            raise RuntimeError("błąd po starcie bloku")
    with pytest.raises(BladTransakcji):
        granica_wpisow(conn)
