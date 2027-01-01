"""Zajęcie bazy przez osobny proces, żeby testy sprawdzały blokadę między procesami, a nie tylko między połączeniami.

Proces czeka na zamknięcie stdin, więc nie potrzebuje uśpień. Blokada trwa do wyjścia z bloku.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Tryb wyłączny jak w blokadzie przełączenia. W WAL `locking_mode` blokuje czytelników, a w rollback journal
# dopiero `BEGIN EXCLUSIVE` trzyma wyłączny zamek, bo `locking_mode` sam zostawia tylko wspólny.
_WYLACZNY = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None)
c.execute("PRAGMA locking_mode = EXCLUSIVE")
c.execute("BEGIN EXCLUSIVE")
c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
print("zajete", flush=True)
sys.stdin.read()
c.close()
"""

# Transakcja zapisu bez zatwierdzenia: czytelnik powinien widzieć tylko to, co zatwierdzono.
_NIEZATWIERDZONY_ZAPIS = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None)
c.execute("BEGIN IMMEDIATE")
c.execute("INSERT INTO t VALUES (999, 'niezatwierdzone')")
print("zajete", flush=True)
sys.stdin.read()
c.execute("ROLLBACK")
c.close()
"""


@contextmanager
def wylaczna(plik: Path) -> Iterator[None]:
    """Trzyma `plik` w trybie wyłącznym do wyjścia z bloku."""
    with _proces(_WYLACZNY, plik):
        yield


@contextmanager
def niezatwierdzony_zapis(plik: Path) -> Iterator[None]:
    """Trzyma otwartą transakcję zapisu do tabeli `t` do wyjścia z bloku. Nic z niej nie jest zatwierdzone."""
    with _proces(_NIEZATWIERDZONY_ZAPIS, plik):
        yield


@contextmanager
def _proces(skrypt: str, plik: Path) -> Iterator[None]:
    proces = subprocess.Popen(
        [sys.executable, "-B", "-c", skrypt, str(plik)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proces.stdin is not None
    assert proces.stdout is not None
    try:
        assert proces.stdout.readline().strip() == "zajete"
        yield
    finally:
        proces.stdin.close()
        assert proces.wait(timeout=30) == 0
