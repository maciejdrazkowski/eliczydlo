"""Dane schematów podatkowych (MDR): rodzaj, rola, podstawa korzystającego i wpisy rejestru informacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class PodstawaKorzystajacego(Enum):
    PROMOTOR_NIE_WYSTEPUJE = "promotor_nie_wystepuje"
    NIE_POINFORMOWANY = "nie_poinformowany"
    POINFORMOWANY_O_OBOWIAZKU = "poinformowany_o_obowiazku"


class RodzajMdr(Enum):
    SCHEMAT = "schemat"
    STOSOWANIE = "stosowanie"


class RolaWMdr(Enum):
    PROMOTOR = "promotor"
    KORZYSTAJACY = "korzystajacy"


class PodatekSchematu(Enum):
    DOCHODOWY = "dochodowy"
    INNY = "inny"
    VAT = "vat"
    AKCYZA = "akcyza"


@dataclass(frozen=True, slots=True)
class DaneStosowania:
    koniec_okresu: date
    zgloszony_przed_zmiana: bool
    transgraniczny: bool


@dataclass(frozen=True, slots=True)
class StanMdr:
    id: int
    rodzaj: RodzajMdr
    # Termin przekazania liczy reguła, więc wpis go nie przechowuje.
    przekaz_do: date | None
    przekazano: date | None
    potwierdzono: date | None
    nsp: str | None
    wycofano: date | None
    powod_wycofania: str | None
    uwaga: str


@dataclass(frozen=True, slots=True)
class DodajMdr:
    rodzaj: RodzajMdr
    # Podatek służy tylko do odmowy, bo VAT i akcyza nie mają zgłoszenia. Wpis go nie zapisuje.
    podatek: PodatekSchematu
    rola: RolaWMdr | None
    podstawa: PodstawaKorzystajacego | None
    data_zdarzenia: date | None
    poinformowano: date | None
    rok: int | None
    koniec_okresu: date | None
    nsp: str | None
    korzysc: Decimal | None
    korzysc_szacunkowa: bool
    transgraniczny: bool
    zgloszony_przed_zmiana: bool


@dataclass(frozen=True, slots=True)
class PrzekazanoMdr:
    id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class PotwierdzenieMdr:
    id: int
    dzien: date
    nsp: str


@dataclass(frozen=True, slots=True)
class PoprawMdr:
    id: int
    dane: DodajMdr
    przekazano: date | None


@dataclass(frozen=True, slots=True)
class WycofajMdr:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazMdr:
    pass


@dataclass(frozen=True, slots=True)
class ListaMdr:
    wiersze: tuple[StanMdr, ...]
