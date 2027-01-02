"""Dane kosztu płac: rodzaj należności i daty, z których wynika dzień kosztu podatkowego. Bez reguł i bazy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajKosztuPlac(Enum):
    NALEZNOSC_PRACOWNIKA = auto()
    SKLADKI_PLATNIKA_PRACOWNIK = auto()
    PPK = auto()
    ZLECENIE = auto()
    WYNAGRODZENIE_ZARZADU = auto()
    SKLADKI_PLATNIKA_ZLECENIE = auto()


@dataclass(frozen=True, slots=True)
class DaneKosztuPlac:
    rodzaj: RodzajKosztuPlac
    # Ujemna przy stornie, z tymi samymi dniami co pozycja, którą storno koryguje.
    kwota: Decimal
    # Termin wypłaty, składek albo wpłaty PPK. Przy zleceniu, zarządzie i składkach od zlecenia to None.
    termin: date | None
    # Dzień wypłaty, wpłaty składek albo przekazania PPK. None oznacza, że kwota nie została zapłacona.
    zaplacono: date | None
    # Dzień rachunku albo listy. Wymagany przy zleceniu i wynagrodzeniu zarządu.
    dzien_dowodu: date | None
