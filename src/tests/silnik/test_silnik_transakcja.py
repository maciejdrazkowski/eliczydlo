import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.silnik import transakcja as transakcja_modul
from eliczydlo.silnik.transakcja import (
    BladTransakcji,
    po_zatwierdzeniu,
    przed_zatwierdzeniem,
    transakcja,
    wymagaj_aktywnej,
    zajeta,
)


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    polaczenie = sqlite3.connect(":memory:", isolation_level=None)
    polaczenie.execute("CREATE TABLE t (x INTEGER NOT NULL) STRICT")
    polaczenie.execute("CREATE TABLE duze (b BLOB) STRICT")
    yield polaczenie
    polaczenie.close()


def _wartosci(conn: sqlite3.Connection) -> list[int]:
    wiersze: list[tuple[int]] = conn.execute("SELECT x FROM t ORDER BY x").fetchall()
    return [wiersz[0] for wiersz in wiersze]


@pytest.fixture
def pelny_dysk(conn: sqlite3.Connection) -> sqlite3.Connection:
    # Limit równy bieżącemu rozmiarowi bazy: wiersz większy od wolnego miejsca dostaje prawdziwy SQLITE_FULL
    strony = conn.execute("PRAGMA page_count").fetchone()[0]
    conn.execute(f"PRAGMA max_page_count = {strony}")
    return conn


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


def test_przed_zatwierdzeniem_poza_blokiem_daje_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        przed_zatwierdzeniem(conn, lambda: None)


def test_akcja_przed_zatwierdzeniem_wykonuje_sie_w_transakcji_przed_commitem(conn: sqlite3.Connection) -> None:
    w_transakcji: list[bool] = []
    with transakcja(conn):
        przed_zatwierdzeniem(conn, lambda: w_transakcji.append(conn.in_transaction))
        assert w_transakcji == []
    assert w_transakcji == [True]


def test_blad_akcji_przed_zatwierdzeniem_wycofuje_caly_blok(conn: sqlite3.Connection) -> None:
    def zepsuta() -> None:
        raise ValueError("brak wpisu")

    with pytest.raises(ValueError, match="brak wpisu"):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            przed_zatwierdzeniem(conn, zepsuta)
    assert _wartosci(conn) == []
    # Stos poziomów jest czysty, więc kolejny blok działa bez śladu po poprzednim.
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (2)")
    assert _wartosci(conn) == [2]


def test_akcja_przed_zatwierdzeniem_z_bloku_wewnetrznego_czeka_na_zewnetrzny(conn: sqlite3.Connection) -> None:
    w_transakcji: list[bool] = []
    with transakcja(conn):
        with transakcja(conn):
            przed_zatwierdzeniem(conn, lambda: w_transakcji.append(conn.in_transaction))
        assert w_transakcji == []
    assert w_transakcji == [True]


def test_akcja_przed_zatwierdzeniem_wycofanego_bloku_sie_nie_wykonuje(conn: sqlite3.Connection) -> None:
    wykonane: list[bool] = []
    with pytest.raises(ValueError):
        with transakcja(conn):
            przed_zatwierdzeniem(conn, lambda: wykonane.append(True))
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


def test_pelny_dysk_w_bloku_zewnetrznym_daje_pierwotny_blad(pelny_dysk: sqlite3.Connection) -> None:
    # SQLite sam wycofuje transakcję przy SQLITE_FULL, więc blok nie może zgłosić błędu programu
    with pytest.raises(sqlite3.OperationalError) as blad:
        with transakcja(pelny_dysk):
            pelny_dysk.execute("INSERT INTO t VALUES (1)")
            pelny_dysk.execute("INSERT INTO duze VALUES (zeroblob(1048576))")
    assert blad.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    assert _wartosci(pelny_dysk) == []
    with pytest.raises(BladTransakcji):
        wymagaj_aktywnej(pelny_dysk, "test")


def test_pelny_dysk_w_bloku_zagniezdzonym_daje_pierwotny_blad(pelny_dysk: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.OperationalError) as blad:
        with transakcja(pelny_dysk):
            pelny_dysk.execute("INSERT INTO t VALUES (1)")
            with transakcja(pelny_dysk):
                pelny_dysk.execute("INSERT INTO t VALUES (2)")
                pelny_dysk.execute("INSERT INTO duze VALUES (zeroblob(1048576))")
    assert blad.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    assert _wartosci(pelny_dysk) == []
    with pytest.raises(BladTransakcji):
        wymagaj_aktywnej(pelny_dysk, "test")


# Limit pamięci SQLite obejmuje cały proces i nie da się go zdjąć, więc próba ma własny proces.
PROBA_BRAKU_PAMIECI = """
import sqlite3

from eliczydlo.silnik.transakcja import transakcja

conn = sqlite3.connect(":memory:", isolation_level=None)
conn.execute("CREATE TABLE t (x INTEGER NOT NULL) STRICT")
conn.execute("CREATE TABLE duze (b BLOB) STRICT")
conn.execute("PRAGMA hard_heap_limit = 2000000")
try:
    with transakcja(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        conn.execute("INSERT INTO duze VALUES (zeroblob(50000000))")
except MemoryError:
    print("MemoryError", conn.execute("SELECT count(*) FROM t").fetchone()[0])
"""


def test_brak_pamieci_w_bloku_daje_pierwotny_blad() -> None:
    # SQLITE_NOMEM też wycofuje transakcję, a sqlite3 zgłasza go jako MemoryError.
    wynik = subprocess.run(
        [sys.executable, "-B", "-c", PROBA_BRAKU_PAMIECI],
        capture_output=True,
        text=True,
        cwd=Path(transakcja_modul.__file__).parents[2],
        timeout=60,
    )
    assert (wynik.returncode, wynik.stdout.split(), wynik.stderr) == (0, ["MemoryError", "0"], "")


def test_rollback_w_srodku_i_wyjatek_daja_blad_transakcji(conn: sqlite3.Connection) -> None:
    with pytest.raises(BladTransakcji):
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            conn.rollback()
            raise ValueError("awaria po rollback")
    assert _wartosci(conn) == []
