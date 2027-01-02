"""Dane korekty zeznania, zwrotu nadpłaty i urzędu właściwego dla okresu rozliczeniowego."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


@dataclass(frozen=True, slots=True)
class DaneKorekty:
    nadplata_z_korekty: Decimal
    zobowiazanie_przed: Decimal
    zobowiazanie_po: Decimal


class SposobZlozenia(Enum):
    ELEKTRONICZNIE = auto()
    PAPIEROWO = auto()


@dataclass(frozen=True, slots=True)
class DaneZwrotu:
    zlozono: date
    uznane_za_zlozone: date
    sposob: SposobZlozenia
    korekta: bool
    termin_zlozenia: date


class MomentZmiany(Enum):
    BEZ_ZMIANY = auto()
    W_OKRESIE = auto()
    PO_OKRESIE = auto()


class Sprawa(Enum):
    OKRES_ROZLICZENIOWY = auto()
    ZALICZKA_DOCHODOWA = auto()
    PODATEK_DOCHODOWY_ROKU = auto()


@dataclass(frozen=True, slots=True)
class DaneUrzeduOkresu:
    sprawa: Sprawa
    moment: MomentZmiany
    urzad_pierwszego_dnia: str
    urzad_po_zmianie: str | None
    # None oznacza, że nie toczy się postępowanie ani kontrola.
    urzad_postepowania: str | None
