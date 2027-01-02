"""Tabela `sprawozdanie_porownawcze`: dane porównawcze wpisane ręcznie. Reguł i odmów tu nie ma."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WierszPorownawczy:
    id: int
    pozycja: str
    kwota_gr: int


def aktywne(conn: sqlite3.Connection, okres_id: int) -> tuple[WierszPorownawczy, ...]:
    wiersze: list[tuple[int, str, int]] = conn.execute(
        "SELECT id, pozycja, kwota_gr FROM sprawozdanie_porownawcze "
        "WHERE okres_obrotowy_id = ? AND wycofano IS NULL ORDER BY id",
        (okres_id,),
    ).fetchall()
    return tuple(WierszPorownawczy(id=id_, pozycja=pozycja, kwota_gr=kwota) for id_, pozycja, kwota in wiersze)


def dodaj(conn: sqlite3.Connection, okres_id: int, pozycja: str, kwota_gr: int, teraz: str) -> int:
    kursor = conn.execute(
        "INSERT INTO sprawozdanie_porownawcze (okres_obrotowy_id, pozycja, kwota_gr, utworzono) VALUES (?, ?, ?, ?)",
        (okres_id, pozycja, kwota_gr, teraz),
    )
    return int(kursor.lastrowid or 0)


def wycofaj(conn: sqlite3.Connection, wiersz_id: int, teraz: str) -> None:
    conn.execute("UPDATE sprawozdanie_porownawcze SET wycofano = ? WHERE id = ?", (teraz, wiersz_id))
