"""SQL profili: odczyt okna na dzień, zapis okna przez `zmien_od` i deklaracje z przyjętą wysyłką.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import date, datetime

from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od


def wiersz_na(conn: sqlite3.Connection, tabela: str, dzien: date) -> sqlite3.Row | None:
    return na_dzien(conn, tabela, dzien)


def zapisz_okno(
    conn: sqlite3.Connection,
    teraz: datetime,
    tabela: str,
    od: date,
    wartosci: Mapping[str, SqlWartosc],
) -> int:
    return zmien_od(conn, tabela, od, wartosci, teraz=teraz)


def deklaracje_z_wysylka(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """Deklaracje, których wysyłka ma numer referencyjny i nie została odrzucona ani nie doszła.

    Wysyłka bez wyniku to wysłana i czekająca na odpowiedź, więc liczy się jak złożona.
    """
    wiersze: list[tuple[str, str, str]] = conn.execute(
        'SELECT d.rodzaj, d.od, d."do" FROM deklaracja AS d '
        "JOIN wysylka AS w ON w.deklaracja_id = d.id "
        "WHERE w.numer_referencyjny IS NOT NULL "
        "AND COALESCE(w.wynik, '') NOT IN ('odrzucone', 'niedoszla')"
    ).fetchall()
    return wiersze
