"""Odczyty i zapis podmiotu firmy: wiersz podmiotu, okna profili i numery REGON i KRS, które nie mają daty."""

from __future__ import annotations

import sqlite3

# Tabele okien profili i formy, które karta firmy pokazuje od najnowszego okna. Nazwy idą do SQL, więc są stałe.
TABELE_OKIEN_PROFILU: tuple[str, ...] = ("forma_prawna", "profil_vat", "profil_urzad", "profil_pit", "profil_cit")


def _wiersze(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...]) -> tuple[sqlite3.Row, ...]:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    kursor.execute(sql, parametry)
    return tuple(kursor.fetchall())


def podmiot_wiersz(conn: sqlite3.Connection) -> sqlite3.Row:
    wiersze = _wiersze(
        conn,
        "SELECT nip, regon, krs, data_rozpoczecia, data_zakonczenia FROM podmiot WHERE id = 1",
        (),
    )
    if not wiersze:
        raise ValueError("Brak wiersza podmiot to błąd programu: firma istnieje, gdy ma wiersz podmiotu.")
    return wiersze[0]


def ustaw_regon_krs(conn: sqlite3.Connection, regon: str | None, krs: str | None) -> None:
    # REGON i KRS nie mają daty, więc zmieniają wiersz podmiotu bez okna i bez oświadczenia.
    conn.execute("UPDATE podmiot SET regon = ?, krs = ? WHERE id = 1", (regon, krs))


def okna_profilu(conn: sqlite3.Connection, tabela: str) -> tuple[sqlite3.Row, ...]:
    if tabela not in TABELE_OKIEN_PROFILU:
        raise ValueError(f"Tabela {tabela} nie jest tabelą okien profilu firmy.")
    return _wiersze(conn, f"SELECT * FROM {tabela} ORDER BY od DESC, id DESC", ())
