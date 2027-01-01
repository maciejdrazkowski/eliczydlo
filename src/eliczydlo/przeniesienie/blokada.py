"""Wyłączny dostęp do pliku SQLite na czas przełączenia i cofnięcia.

Blokada zapada dopiero przy pierwszym odczycie, więc otwarcie od razu go wykonuje. Połączenie
nie przepisuje `-wal` przy zamknięciu: stary program ma zobaczyć swój wpis w `-wal` i wywołać alarm.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from eliczydlo.silnik.odmowa import Odmowa


def zablokuj(plik: Path) -> sqlite3.Connection:
    """Otwiera istniejący plik z wyłącznym dostępem. Inne połączenie dostaje `baza_w_uzyciu`."""
    # Tryb `rw` nie tworzy pliku, którego brak, więc literówka w ścieżce nie zakłada pustej bazy.
    conn = sqlite3.connect(f"{plik.resolve().as_uri()}?mode=rw", uri=True, timeout=0, isolation_level=None)
    try:
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute("PRAGMA locking_mode = EXCLUSIVE")
        conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError as blad:
        conn.close()
        raise Odmowa(
            kod="przeniesienie.baza_w_uzyciu",
            komunikat=f"Stara baza jest w użyciu: {blad}.",
            co_dalej="Zamknij stary program i pozostałe połączenia do tej firmy, a potem uruchom przełączenie ponownie.",
        ) from blad
    return conn
