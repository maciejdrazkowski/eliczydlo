"""SQL ewidencji przychodów ryczałtu: tabela `ryczalt_przychod` i jej odczyt czynnych wpisów roku.

Zapis idzie przez `silnik.baza.zapis`, a ten moduł tylko wskazuje tabelę i czyta wiersze.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.baza.zapis import dodaj_zapis

TABELA = "ryczalt_przychod"


def dowod_juz_jest(conn: sqlite3.Connection, numer_dowodu: str, zrodlo: ZrodloPrzychodu, rok: int) -> bool:
    """Czy czynny wpis tego roku ma ten numer dowodu i to samo źródło przychodu."""
    wiersz = conn.execute(
        f"SELECT 1 FROM {sql_czynne(TABELA)} AS r "
        "WHERE r.numer_dowodu = ? AND r.zrodlo = ? AND r.data_uzyskania BETWEEN ? AND ? LIMIT 1",
        (numer_dowodu, zrodlo.value, f"{rok:04d}-01-01", f"{rok:04d}-12-31"),
    ).fetchone()
    return wiersz is not None


def dodaj(conn: sqlite3.Connection, naglowek: dict[str, SqlWartosc], teraz: datetime) -> int:
    """Wstawia jeden wiersz ewidencji. Wymaga otwartej transakcji, jak każdy zapis silnika."""
    return dodaj_zapis(conn, TABELA, naglowek, teraz=teraz)
