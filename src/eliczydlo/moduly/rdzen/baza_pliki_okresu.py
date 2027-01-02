"""Zapytania o numery plików z deklaracji, UPO i dokumentów w okresie oraz odczyt wiersza `plik`. Nic nie zapisuje."""

from __future__ import annotations

import sqlite3
from datetime import date

# Daty są zapisane jako tekst ISO, więc porównanie tekstowe daje ten sam porządek co kalendarz.


def deklaracje_plik_ids(conn: sqlite3.Connection, od: date, do: date) -> tuple[int, ...]:
    """Pliki zatwierdzonych deklaracji, których koniec leży w okresie, w kolejności numerów wierszy."""
    wiersze: list[tuple[int]] = conn.execute(
        'SELECT plik_id FROM deklaracja WHERE zatwierdzono IS NOT NULL AND "do" BETWEEN ? AND ? ORDER BY id',
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def upo_plik_ids(conn: sqlite3.Connection, od: date, do: date) -> tuple[int, ...]:
    """UPO przyjętych wysyłek deklaracji z okresu, w kolejności numerów wysyłek."""
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT w.upo_plik_id FROM wysylka w JOIN deklaracja d ON d.id = w.deklaracja_id "
        'WHERE d.zatwierdzono IS NOT NULL AND d."do" BETWEEN ? AND ? '
        "AND w.wynik = ? AND w.upo_plik_id IS NOT NULL ORDER BY w.id",
        (od.isoformat(), do.isoformat(), "przyjete"),
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def dokumenty_plik_ids(conn: sqlite3.Connection, od: date, do: date) -> tuple[int, ...]:
    """Pliki niewycofanych dokumentów z datą w okresie, w kolejności numerów dokumentów."""
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT plik_id FROM dokument WHERE wycofano IS NULL AND data_dokumentu BETWEEN ? AND ? ORDER BY id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def plik_do_odczytu(conn: sqlite3.Connection, plik_id: int) -> tuple[str, str, str | None] | None:
    """Nazwa, typ MIME i zapisany skrót wiersza `plik` albo `None`, gdy go nie ma."""
    wiersz: tuple[str, str, str | None] | None = conn.execute(
        "SELECT nazwa, typ_mime, sha256 FROM plik WHERE id = ?", (plik_id,)
    ).fetchone()
    return wiersz
