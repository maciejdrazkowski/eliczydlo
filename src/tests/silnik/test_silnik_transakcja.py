import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.silnik.transakcja import BladTransakcji, po_zatwierdzeniu, transakcja, wymagaj_aktywnej, zajeta


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    polaczenie = sqlite3.connect(":memory:", isolation_level=None)
    polaczenie.execute("CREATE TABLE t (x INTEGER NOT NULL) STRICT")
    yield polaczenie
    polaczenie.close()


def _wartosci(conn: sqlite3.Connection) -> list[int]:
    wiersze: list[tuple[int]] = conn.execute("SELECT x FROM t ORDER BY x").fetchall()
    return [wiersz[0] for wiersz in wiersze]


def test_wycofany_blok_wewnetrzny_zostawia_zapis_zewnetrzny(conn: sqlite3.Connection) -> None:
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        with pytest.raises(ValueError):
            with transakcja(conn):
                conn.execute("INSERT INTO t VALUES (2)")
                raise ValueError("awaria w bloku wewnętrznym")
    assert _wartosci(conn) == [1]


def test_commit_w_srodku_i_wyjatek_daja_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        with transakcja(conn):
            with transakcja(conn):
                conn.commit()
                raise ValueError("awaria po commit")


def test_commit_w_srodku_bez_wyjatku_daje_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        with transakcja(conn):
            with transakcja(conn):
                conn.commit()


def test_wymagaj_aktywnej_poza_blokiem_daje_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        wymagaj_aktywnej(conn, "test")


def test_po_zatwierdzeniu_poza_blokiem_daje_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        po_zatwierdzeniu(conn, lambda: None)


def test_akcja_po_zatwierdzeniu_wykonuje_sie_dopiero_po_bloku_zewnetrznym(conn: sqlite3.Connection) -> None:
    wykonane: list[str] = []
    with transakcja(conn):
        with transakcja(conn):
            po_zatwierdzeniu(conn, lambda: wykonane.append("plik"))
        assert wykonane == []
    assert wykonane == ["plik"]


def test_akcja_po_zatwierdzeniu_wycofanego_bloku_sie_nie_wykonuje(conn: sqlite3.Connection) -> None:
    wykonane: list[str] = []
    with pytest.raises(ValueError):
        with transakcja(conn):
            po_zatwierdzeniu(conn, lambda: wykonane.append("plik"))
            raise ValueError("awaria")
    assert wykonane == []


def test_zajeta_baza_przy_wejsciu_zostawia_czysty_stos(tmp_path: Path) -> None:
    # Inny proces trzyma pisarza: BEGIN rzuca zajętość, a kolejny blok działa bez śladu po poprzednim
    baza = tmp_path / "zajeta.sqlite"
    trzymajacy = sqlite3.connect(baza, isolation_level=None)
    trzymajacy.execute("CREATE TABLE t (x INTEGER NOT NULL) STRICT")
    trzymajacy.execute("BEGIN IMMEDIATE")
    zajety = sqlite3.connect(baza, isolation_level=None, timeout=0.05)
    try:
        with pytest.raises(sqlite3.OperationalError) as blad:
            with transakcja(zajety):
                zajety.execute("INSERT INTO t VALUES (1)")
        assert zajeta(blad.value)
    finally:
        trzymajacy.execute("ROLLBACK")
    with transakcja(zajety):
        zajety.execute("INSERT INTO t VALUES (2)")
    assert zajety.execute("SELECT x FROM t").fetchall() == [(2,)]
    zajety.close()
    trzymajacy.close()