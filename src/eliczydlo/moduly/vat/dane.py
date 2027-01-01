"""Dane reguł limitu zwolnienia z VAT: czynności z datami i wartościami oraz wartość do limitu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajCzynnosci(Enum):
    SPRZEDAZ_KRAJOWA = auto()
    SPRZEDAZ_DO_UE = auto()
    EKSPORT = auto()
    ZWOLNIONA_PRZEDMIOTOWO = auto()
    ZWOLNIONA_NIERUCHOMOSCI_FINANSE_UBEZPIECZENIA = auto()
    ZWOLNIONA_POMOCNICZA = auto()
    SRODEK_TRWALY = auto()
    ODLEGLOSC_POZA_KRAJEM = auto()
    IMPORT_NA_ODLEGLOSC_POZA_KRAJEM = auto()
    PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE = auto()


@dataclass(frozen=True, slots=True)
class Czynnosc:
    id: str
    dzien: date
    rodzaj: RodzajCzynnosci
    wartosc_bez_podatku: Decimal


@dataclass(frozen=True, slots=True)
class DaneLimitu:
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneRozpoczecia:
    pierwsza_czynnosc: date
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneDrugiegoRoku:
    pierwsza_czynnosc: date
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneWartosci:
    wartosc: Decimal
    powiazany_zaniza: bool
    wartosc_rynkowa: Decimal | None
