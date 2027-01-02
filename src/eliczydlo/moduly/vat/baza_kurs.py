"""Odczyt zasady kursu z ustawień rdzenia: okno obowiązującej zasady i jej historia.

Tabela `ustawienie` należy do rdzenia, więc tu czyta się ją tylko do odczytu.
Zapis idzie przez `rdzen.usluga_zapisy`.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.moduly.vat.dane_kurs import KLUCZ_ZASADY, ZasadaKursu, wartosc_ustawienia, zasada_z_ustawienia
from eliczydlo.silnik.baza.okno import na_dzien


def zasada_na(conn: sqlite3.Connection, dzien: date) -> tuple[ZasadaKursu, date] | None:
    """Zasada z okna obejmującego dzień i początek tego okna. Brak okna to None, czyli kurs NBP bez początku."""
    wiersz = na_dzien(conn, "ustawienie", dzien, {"klucz": KLUCZ_ZASADY})
    if wiersz is None:
        return None
    return zasada_z_ustawienia(str(wiersz["wartosc"])), date.fromisoformat(str(wiersz["od"]))


def byla_dochodowa(conn: sqlite3.Connection, przed: date) -> bool:
    # Okno z zasadą dochodową może leżeć przed przerwą w ustawieniu,
    # więc patrzymy na wszystkie wcześniejsze okna, a nie tylko na sąsiednie.
    wiersz = conn.execute(
        "SELECT 1 FROM ustawienie WHERE klucz = ? AND wartosc = ? AND od < ? LIMIT 1",
        (KLUCZ_ZASADY, wartosc_ustawienia(ZasadaKursu.PODATEK_DOCHODOWY), przed.isoformat()),
    ).fetchone()
    return wiersz is not None
