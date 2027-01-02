"""SQL ostrzeżeń o niewypłacalności: ostrzeżenie to wpis `obliczenie_zapisane` z tym rodzajem. Tylko te funkcje go czytają."""

from __future__ import annotations

import sqlite3

# Rodzaj wpisu w `obliczenie_zapisane`. Złożenia i oświadczenia zapisują się w swoich tabelach.
RODZAJ_OSTRZEZENIA = "niewyplacalnosc"


def najnowsze_ostrzezenie(conn: sqlite3.Connection) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM obliczenie_zapisane WHERE rodzaj = ? ORDER BY id DESC LIMIT 1",
        (RODZAJ_OSTRZEZENIA,),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def jest_ostrzezenie(conn: sqlite3.Connection, obliczenie_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM obliczenie_zapisane WHERE id = ? AND rodzaj = ?",
        (obliczenie_id, RODZAJ_OSTRZEZENIA),
    ).fetchone()
    return wiersz is not None
