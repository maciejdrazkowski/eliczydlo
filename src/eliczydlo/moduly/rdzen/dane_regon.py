"""Dane numeru REGON: rodzaj numeru, wejście sprawdzenia i jego wynik jest w `silnik.slad`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum


class RodzajRegon(Enum):
    PODMIOT = "podmiot"
    JEDNOSTKA_LOKALNA = "jednostka_lokalna"


@dataclass(frozen=True, slots=True)
class DaneNumeruRegon:
    numer: str
    rodzaj: RodzajRegon
    regon_podmiotu: str | None


@dataclass(frozen=True, slots=True)
class SprawdzRegon:
    numer: str
    rodzaj: RodzajRegon
    dzien: date
