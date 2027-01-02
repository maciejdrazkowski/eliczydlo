"""SQL reguł nabywcy ryczałtu: tabela `regula_przychodu` i jej odczyt.

Wiersz reguły zmienia się w miejscu. Zapis i zmiany pisze usługa, która dopisuje też dziennik.
Odczyt zwraca krotki w kolejności `KOLUMNY`, a zamianę na dane robi usługa.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import dodaj_zapis

TABELA = "regula_przychodu"
KOLUMNY = "id, nabywca_kraj, nabywca_numer, zrodlo, punkt, podmiot_powiazany, wycofano"

# Wiersz w kolejności `KOLUMNY`: id, kraj, numer, źródło, punkt, powiązanie (0 albo 1), wycofano (NULL = czynna).
type Wiersz = tuple[int, str, str, str, str, int | None, str | None]


def wczytaj(conn: sqlite3.Connection, kraj: str, numer: str) -> Wiersz | None:
    """Reguła tego nabywcy, także wycofana. Nabywca ma najwyżej jeden wiersz."""
    wiersz: Wiersz | None = conn.execute(
        f"SELECT {KOLUMNY} FROM {TABELA} WHERE nabywca_kraj = ? AND nabywca_numer = ?",
        (kraj, numer),
    ).fetchone()
    return wiersz


def wczytaj_po_id(conn: sqlite3.Connection, regula_id: int) -> Wiersz | None:
    wiersz: Wiersz | None = conn.execute(f"SELECT {KOLUMNY} FROM {TABELA} WHERE id = ?", (regula_id,)).fetchone()
    return wiersz


def lista(conn: sqlite3.Connection, wycofane: bool) -> list[Wiersz]:
    """Reguły w kolejności zapisu. Bez `wycofane` zostają tylko czynne."""
    warunek = "" if wycofane else " WHERE wycofano IS NULL"
    wiersze: list[Wiersz] = conn.execute(f"SELECT {KOLUMNY} FROM {TABELA}{warunek} ORDER BY id").fetchall()
    return wiersze


def dodaj(conn: sqlite3.Connection, naglowek: dict[str, SqlWartosc], teraz: datetime) -> int:
    """Wstawia nową regułę. Wymaga otwartej transakcji, jak każdy zapis silnika."""
    return dodaj_zapis(conn, TABELA, naglowek, teraz=teraz)


def ustaw(conn: sqlite3.Connection, regula_id: int, zmiana: dict[str, SqlWartosc]) -> None:
    """Zmienia kolumny reguły. Nazwy kolumn idą z kodu, nigdy od użytkownika."""
    ustawienia = ", ".join(f"{kolumna} = ?" for kolumna in zmiana)
    conn.execute(f"UPDATE {TABELA} SET {ustawienia} WHERE id = ?", (*zmiana.values(), regula_id))
