"""Dane zamknięcia ksiąg: księgi, które się zamyka, i wiersz zamknięcia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from eliczydlo.silnik.okres import Okres


class KsiegaZamykana(StrEnum):
    # Wartości są w CHECK kolumny `zamkniecie.ksiega`, więc zmiana wymaga nowej migracji.
    KPIR = "kpir"
    RYCZALT = "ryczalt"
    VAT = "vat"
    HANDLOWE = "handlowe"


@dataclass(frozen=True, slots=True)
class Zamkniecie:
    # Trzy pola są puste w wierszu przeniesionym ze starego programu, który ich nie zapisywał.
    id: int
    ksiega: KsiegaZamykana
    okres: Okres
    suma_kontrolna: str | None
    wersja_danych: str | None
    obliczenie_id: int | None
    utworzono: datetime
