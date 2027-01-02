"""Zapis końca działalności w wierszu podmiotu. Wołający otwiera transakcję i sprawdza, że baza jest aktywna."""

from __future__ import annotations

import sqlite3
from datetime import date


def ustaw_zakonczenie(conn: sqlite3.Connection, dzien: date | None) -> None:
    # `None` przywraca działalność, bo brak końca znaczy, że firma działa.
    conn.execute(
        "UPDATE podmiot SET data_zakonczenia = ? WHERE id = 1",
        (None if dzien is None else dzien.isoformat(),),
    )
