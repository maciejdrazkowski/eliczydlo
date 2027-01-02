"""Odczyt zasady kursu z ustawień rdzenia: okno obowiązującej zasady i jej historia.

Tabela `ustawienie` należy do rdzenia, więc tu czyta się ją tylko do odczytu.
Zapis idzie przez `rdzen.usluga_zapisy`.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from eliczydlo.moduly.vat.dane_kurs import KLUCZ_ZASADY, ZasadaKursu, wartosc_ustawienia, zasada_z_ustawienia
from eliczydlo.silnik.baza.okno import na_dzien


def zasada_na(conn: sqlite3.Connection, dzien: date) -> tuple[ZasadaKursu, date] | None:
    """Zasada z okna obejmującego dzień i początek tego okna. Brak okna to None, czyli kurs NBP bez początku."""
    wiersz = na_dzien(conn, "ustawienie", dzien, {"klucz": KLUCZ_ZASADY})
    if wiersz is None:
        return None
    return zasada_z_ustawienia(str(wiersz["wartosc"])), date.fromisoformat(str(wiersz["od"]))


def poczatek_po_dochodowej(conn: sqlite3.Connection, przed: date) -> date | None:
    """Pierwszy dzień po ostatnim oknie z zasadą dochodową, które zaczyna się przed `przed`. None, gdy go nie było.

    To dzień, od którego liczy się 12 miesięcy po rezygnacji z zasady dochodowej (art. 31a ust. 2c). Po kolejnych
    zmianach NBP i EBC ten dzień się nie przesuwa, bo przepis liczy od rezygnacji, a nie od ostatniej zmiany.
    """
    # Okno z zasadą dochodową może leżeć przed przerwą w ustawieniu,
    # więc patrzymy na wszystkie wcześniejsze okna, a nie tylko na sąsiednie.
    wiersz = conn.execute(
        'SELECT "do" FROM ustawienie WHERE klucz = ? AND wartosc = ? AND od < ? ORDER BY od DESC LIMIT 1',
        (KLUCZ_ZASADY, wartosc_ustawienia(ZasadaKursu.PODATEK_DOCHODOWY), przed.isoformat()),
    ).fetchone()
    if wiersz is None:
        return None
    koniec = wiersz[0]
    if koniec is None:
        raise ValueError("Okno z zasadą dochodową bez końca przed obecną zasadą to błąd programu.")
    return date.fromisoformat(str(koniec)) + timedelta(days=1)
