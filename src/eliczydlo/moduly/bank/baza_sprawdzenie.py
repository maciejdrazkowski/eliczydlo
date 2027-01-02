"""Zapytania i zapisy sprawdzeń kontrahentów. Funkcje nie sprawdzają reguł, to robi usługa."""

from __future__ import annotations

import sqlite3

# Kolejność kolumn jak w `Wiersz`.
_KOLUMNY = "id, rodzaj, nip, rachunek, na_dzien, wynik, id_zapytania, chwila_zapytania, blad"

type Wiersz = tuple[int, str, str, str | None, str, int | None, str | None, str | None, str | None]


def wstaw(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    nip: str,
    rachunek_podany: str | None,
    rachunek: str | None,
    na_dzien: str,
    wynik: int | None,
    id_zapytania: str | None,
    chwila: str | None,
    blad: str | None,
    faktura_zakupu_id: int | None,
    utworzono: str,
) -> int:
    kursor = conn.execute(
        "INSERT INTO kontrahent_sprawdzenie (rodzaj, nip, rachunek_podany, rachunek, na_dzien, wynik, id_zapytania, "
        "chwila_zapytania, blad, faktura_zakupu_id, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rodzaj,
            nip,
            rachunek_podany,
            rachunek,
            na_dzien,
            wynik,
            id_zapytania,
            chwila,
            blad,
            faktura_zakupu_id,
            utworzono,
        ),
    )
    return int(kursor.lastrowid or 0)


def najnowszy_wynik(
    conn: sqlite3.Connection, rodzaj: str, nip: str, rachunek: str | None, na_dzien: str
) -> Wiersz | None:
    # `rachunek IS ?` dopasowuje też wiersz bez rachunku, a wiersz z błędem nie ma wyniku i odpada.
    return conn.execute(
        f"SELECT {_KOLUMNY} FROM kontrahent_sprawdzenie "
        "WHERE rodzaj = ? AND nip = ? AND rachunek IS ? AND na_dzien = ? AND wynik IS NOT NULL "
        "ORDER BY id DESC LIMIT 1",
        (rodzaj, nip, rachunek, na_dzien),
    ).fetchone()


def historia(conn: sqlite3.Connection, nip: str) -> list[Wiersz]:
    return conn.execute(
        f"SELECT {_KOLUMNY} FROM kontrahent_sprawdzenie WHERE nip = ? ORDER BY id DESC", (nip,)
    ).fetchall()
