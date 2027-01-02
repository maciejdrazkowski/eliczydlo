"""Zapytania o wiersze `plik` i `plik_oczekujacy`. Ścieżek tu nie przepisuje się, bo wiersz `plik` jest niezmienny."""

from __future__ import annotations

import sqlite3


def wiersze_plikow(conn: sqlite3.Connection) -> tuple[tuple[int, str, str | None], ...]:
    wiersze: list[tuple[int, str, str | None]] = conn.execute(
        "SELECT id, nazwa, sciezka FROM plik ORDER BY id"
    ).fetchall()
    return tuple(wiersze)


def plik_po_id(conn: sqlite3.Connection, plik_id: int) -> tuple[str, str | None] | None:
    """Nazwa i zapisana ścieżka wiersza `plik` albo `None`, gdy go nie ma."""
    wiersz: tuple[str, str | None] | None = conn.execute(
        "SELECT nazwa, sciezka FROM plik WHERE id = ?", (plik_id,)
    ).fetchone()
    return wiersz


def nazwa_pliku_dla_sciezki(conn: sqlite3.Connection, sciezka: str) -> str | None:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT nazwa FROM plik WHERE sciezka = ? LIMIT 1", (sciezka,)
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def wiersze_oczekujace(conn: sqlite3.Connection) -> tuple[tuple[int, str, bytes], ...]:
    wiersze: list[tuple[int, str, bytes]] = conn.execute(
        "SELECT id, sciezka, bajty FROM plik_oczekujacy ORDER BY id"
    ).fetchall()
    return tuple(wiersze)


def usun_oczekujacy(conn: sqlite3.Connection, oczekujacy_id: int) -> None:
    conn.execute("DELETE FROM plik_oczekujacy WHERE id = ?", (oczekujacy_id,))
