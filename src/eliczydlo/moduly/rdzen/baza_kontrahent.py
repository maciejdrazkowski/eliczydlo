"""SQL kartoteki kontrahentów: odczyt wierszy, wstawienie, zmiana danych i wycofanie. Reguł tu nie ma, sprawdza je usługa.

Zapisy działają w transakcji, którą otwiera wołający. Dziennik pisze usługa w tej samej transakcji.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import datetime

from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import dodaj_zapis


def _wiersze(conn: sqlite3.Connection, sql: str, parametry: Sequence[SqlWartosc]) -> tuple[sqlite3.Row, ...]:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return tuple(kursor.execute(sql, tuple(parametry)).fetchall())


def wiersz(conn: sqlite3.Connection, kontrahent_id: int) -> sqlite3.Row | None:
    wiersze = _wiersze(conn, "SELECT * FROM kontrahent WHERE id = ?", (kontrahent_id,))
    return wiersze[0] if wiersze else None


def wiersze(conn: sqlite3.Connection, z_wycofanymi: bool) -> tuple[sqlite3.Row, ...]:
    if z_wycofanymi:
        return _wiersze(conn, "SELECT * FROM kontrahent ORDER BY id", ())
    return _wiersze(conn, "SELECT * FROM kontrahent WHERE wycofano IS NULL ORDER BY id", ())


def po_nip(conn: sqlite3.Connection, nip: str) -> sqlite3.Row | None:
    wiersze_nip = _wiersze(conn, "SELECT * FROM kontrahent WHERE nip = ?", (nip,))
    return wiersze_nip[0] if wiersze_nip else None


def po_identyfikatorze(conn: sqlite3.Connection, identyfikator: str) -> sqlite3.Row | None:
    wiersze_id = _wiersze(conn, "SELECT * FROM kontrahent WHERE identyfikator = ?", (identyfikator,))
    return wiersze_id[0] if wiersze_id else None


def wstaw(conn: sqlite3.Connection, teraz: datetime, wartosci: Mapping[str, SqlWartosc]) -> int:
    return dodaj_zapis(conn, "kontrahent", wartosci, teraz=teraz)


def zmien(conn: sqlite3.Connection, kontrahent_id: int, wartosci: Mapping[str, SqlWartosc]) -> None:
    ustawienia = ", ".join(f"{kolumna} = ?" for kolumna in wartosci)
    conn.execute(
        f"UPDATE kontrahent SET {ustawienia} WHERE id = ?",
        (*wartosci.values(), kontrahent_id),
    )


def ustaw_wycofanie(conn: sqlite3.Connection, kontrahent_id: int, wycofano: str | None) -> None:
    conn.execute("UPDATE kontrahent SET wycofano = ? WHERE id = ?", (wycofano, kontrahent_id))
