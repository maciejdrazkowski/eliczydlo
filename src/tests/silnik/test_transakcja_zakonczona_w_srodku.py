"""Blok zewnętrzny, w którym commit albo rollback zabrał transakcję, zgłasza błąd zamiast udawać sukces."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

import pytest

from eliczydlo.silnik.transakcja import BladTransakcji, po_zatwierdzeniu, transakcja


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    polaczenie = sqlite3.connect(":memory:", isolation_level=None)
    polaczenie.execute("CREATE TABLE t (x INTEGER NOT NULL) STRICT")
    yield polaczenie
    polaczenie.close()


def _wartosci(conn: sqlite3.Connection) -> list[int]:
    wiersze: list[tuple[int]] = conn.execute("SELECT x FROM t ORDER BY x").fetchall()
    return [wiersz[0] for wiersz in wiersze]


def test_commit_w_zewnetrznym_bloku_daje_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            conn.commit()
            conn.execute("INSERT INTO t VALUES (2)")

    # Błąd zdejmuje blok ze stosu, więc kolejny blok na tym połączeniu jest znowu zewnętrzny.
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (3)")
    assert 3 in _wartosci(conn)


def test_rollback_w_zewnetrznym_bloku_nie_uruchamia_akcji_po_zatwierdzeniu(conn: sqlite3.Connection) -> None:
    wykonane: list[str] = []
    with pytest.raises(BladTransakcji):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            po_zatwierdzeniu(conn, lambda: wykonane.append("plik"))
            conn.rollback()

    assert wykonane == []


def test_commit_w_zewnetrznym_bloku_z_wyjatkiem_daje_blad_z_przyczyna(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji) as blad:
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            conn.commit()
            raise ValueError("awaria po commit")

    assert isinstance(blad.value.__cause__, ValueError)
