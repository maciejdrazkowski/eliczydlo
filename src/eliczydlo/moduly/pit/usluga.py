"""Usługi modułu PIT dla innych modułów i operacji. Każda leży w pliku swojego tematu, tutaj jest tylko eksport."""

from __future__ import annotations

from eliczydlo.moduly.pit.usluga_informacje import (
    dodaj_informacje,
    informacje_roku,
    nazwa_zrodla,
    wycofaj_informacje,
    zestawienie_informacji,
)
from eliczydlo.moduly.pit.usluga_waluty import przeliczenie_waluty, roznica_kursowa
from eliczydlo.moduly.pit.usluga_zagranica_opp import abolicyjna_roku, kwota_opp

__all__ = [
    "abolicyjna_roku",
    "dodaj_informacje",
    "informacje_roku",
    "kwota_opp",
    "nazwa_zrodla",
    "przeliczenie_waluty",
    "roznica_kursowa",
    "wycofaj_informacje",
    "zestawienie_informacji",
]
