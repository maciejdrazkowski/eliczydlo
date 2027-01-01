"""Kopia bazy z jednej chwili: zajęta baza odmawia w limicie czasu, a WAL z piszącym daje spójną kopię.

Dane są fikcyjne i małe. Zajęcie bazy robi osobny proces z `tests.atrapy.zajecie_bazy`.
"""

from __future__ import annotations

import errno
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.kopiowanie import czy_brak_miejsca, skopiuj_baze
from tests.atrapy.zajecie_bazy import niezatwierdzony_zapis, wylaczna

# Pisarz dopisuje pary wierszy w jednej transakcji, więc kompletna kopia ma każdą grupę dokładnie dwa razy.
_PISARZ = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=10)
for g in range(int(sys.argv[2])):
    c.execute("BEGIN IMMEDIATE")
    c.execute("INSERT INTO t VALUES (?, 'x')", (g + 10000,))
    c.execute("INSERT INTO t VALUES (?, 'y')", (g + 10000,))
    c.execute("COMMIT")
"""

# Próba wyłącznego zapisu bez czekania: wynik pokazuje, czy migawka czytelnika blokuje taki zapis.
_PROBA_WYLACZNOSCI = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=0)
try:
    c.execute("BEGIN EXCLUSIVE")
    print("wzial")
except sqlite3.OperationalError as blad:
    print(blad)
"""

# Wiele wierszy, żeby pełny dysk trafił w zapis, a nie w samo założenie tabeli.
_DUZO = 400


def _baza(plik: Path, *, wal: bool) -> Path:
    conn = sqlite3.connect(plik, isolation_level=None)
    try:
        if wal:
            conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE t (g INTEGER, k TEXT)")
        for g in range(200):
            conn.execute("INSERT INTO t VALUES (?, 'x')", (g,))
            conn.execute("INSERT INTO t VALUES (?, 'y')", (g,))
    finally:
        conn.close()
    return plik


def _niepelne_grupy(kopia: Path) -> int:
    conn = sqlite3.connect(kopia)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM (SELECT g FROM t GROUP BY g HAVING COUNT(*) != 2)").fetchone()[0])
    finally:
        conn.close()


def _wiersze(kopia: Path) -> list[tuple[int, str]]:
    conn = sqlite3.connect(kopia)
    try:
        return conn.execute("SELECT g, k FROM t").fetchall()
    finally:
        conn.close()


def test_zajeta_baza_odmawia_w_limicie_i_nie_zostawia_kopii(tmp_path: Path) -> None:
    stara = _baza(tmp_path / "stara.db", wal=True)
    cel = tmp_path / "kopia.db"
    zrodlo = otworz(stara, tylko_odczyt=True)
    try:
        with wylaczna(stara):
            przed = zrodlo.execute("PRAGMA busy_timeout").fetchone()
            t0 = time.monotonic()
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                skopiuj_baze(zrodlo, cel, limit_ms=200)
            czas = time.monotonic() - t0

        # Odmowa przychodzi po limicie, a nie po czekaniu bez końca: stare wywołanie `backup` wisiało.
        assert czas < 5
        assert not cel.exists()
        assert not zrodlo.in_transaction
        assert zrodlo.execute("PRAGMA busy_timeout").fetchone() == przed
    finally:
        zrodlo.close()


def test_zajeta_baza_w_rollback_journal_odmawia_bez_kopii(tmp_path: Path) -> None:
    stara = _baza(tmp_path / "stara.db", wal=False)
    cel = tmp_path / "kopia.db"
    zrodlo = otworz(stara, tylko_odczyt=True)
    try:
        with wylaczna(stara), pytest.raises(sqlite3.OperationalError):
            skopiuj_baze(zrodlo, cel, limit_ms=200)
        assert not cel.exists()
    finally:
        zrodlo.close()


def test_migawka_blokuje_wylaczny_zapis_zalozony_w_trakcie_kopii(tmp_path: Path) -> None:
    # Po otwarciu migawki kopia nie czeka na nikogo: cudzy wyłączny zapis dostaje odmowę, więc kopia jest jedną chwilą.
    stara = _baza(tmp_path / "stara.db", wal=False)
    zrodlo = sqlite3.connect(f"{stara.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    try:
        zrodlo.execute("BEGIN")
        zrodlo.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        wynik = subprocess.run(
            [sys.executable, "-B", "-c", _PROBA_WYLACZNOSCI, str(stara)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        zrodlo.execute("ROLLBACK")
    finally:
        zrodlo.close()

    assert wynik.stdout.strip() == "database is locked"


def test_rollback_journal_nie_kopiuje_niezatwierdzonego_zapisu(tmp_path: Path) -> None:
    stara = _baza(tmp_path / "stara.db", wal=False)
    cel = tmp_path / "kopia.db"
    zrodlo = otworz(stara, tylko_odczyt=True)
    try:
        with niezatwierdzony_zapis(stara):
            skopiuj_baze(zrodlo, cel, limit_ms=200)
    finally:
        zrodlo.close()

    assert all(g != 999 for g, _ in _wiersze(cel))
    assert _niepelne_grupy(cel) == 0


def test_wal_z_aktywnym_piszacym_daje_kopie_bez_polowy_transakcji(tmp_path: Path) -> None:
    stara = _baza(tmp_path / "stara.db", wal=True)
    pisarz = subprocess.Popen(
        [sys.executable, "-B", "-c", _PISARZ, str(stara), "3000"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        for numer in range(3):
            cel = tmp_path / f"kopia-{numer}.db"
            zrodlo = otworz(stara, tylko_odczyt=True)
            try:
                skopiuj_baze(zrodlo, cel)
            finally:
                zrodlo.close()
            # Kopia z jednej migawki nigdy nie ma połowy transakcji, choć pisarz dopisuje równolegle.
            assert _niepelne_grupy(cel) == 0
            conn = sqlite3.connect(cel)
            try:
                assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            finally:
                conn.close()
    finally:
        assert pisarz.wait(timeout=60) == 0


def test_kopia_nie_zmienia_bajtow_zrodla(tmp_path: Path) -> None:
    stara = _baza(tmp_path / "stara.db", wal=True)
    przed = stara.read_bytes()
    zrodlo = otworz(stara, tylko_odczyt=True)
    try:
        skopiuj_baze(zrodlo, tmp_path / "kopia.db")
    finally:
        zrodlo.close()

    assert stara.read_bytes() == przed


def _pelny_sqlite(plik: Path) -> sqlite3.OperationalError:
    # Prawdziwy SQLITE_FULL: limit stron sprawia, że zapis nie ma już miejsca.
    conn = sqlite3.connect(plik, isolation_level=None)
    conn.execute("PRAGMA max_page_count = 2")
    try:
        conn.execute("CREATE TABLE x (v TEXT)")
        for _ in range(_DUZO):
            conn.execute("INSERT INTO x VALUES (?)", ("y" * 1000,))
    except sqlite3.OperationalError as blad:
        return blad
    finally:
        conn.close()
    raise AssertionError("limit stron nie zgłosił pełnego dysku")


@pytest.mark.parametrize(
    ("blad", "oczekiwany"),
    [
        pytest.param(OSError(errno.ENOSPC, "No space left on device"), True, id="enospc"),
        pytest.param(OSError(errno.EACCES, "Permission denied"), False, id="brak-praw"),
        pytest.param(ValueError("inne"), False, id="inny-blad"),
        pytest.param(sqlite3.ProgrammingError("zamknięte połączenie"), False, id="blad-modulu-bez-kodu"),
    ],
)
def test_czy_brak_miejsca_rozpoznaje_enospc(blad: BaseException, oczekiwany: bool) -> None:
    assert czy_brak_miejsca(blad) is oczekiwany


def test_czy_brak_miejsca_rozpoznaje_sqlite_full(tmp_path: Path) -> None:
    blad = _pelny_sqlite(tmp_path / "pelny.db")

    assert "full" in str(blad)
    assert czy_brak_miejsca(blad)
