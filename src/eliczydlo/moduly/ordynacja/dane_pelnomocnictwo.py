"""Dane pełnomocnictw: rodzaje, postacie, wejścia reguł, polecenia operacji i wyniki. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class RodzajPelnomocnictwa(Enum):
    OGOLNE = auto()
    SZCZEGOLNE = auto()
    DO_DORECZEN = auto()
    DO_DEKLARACJI = auto()
    KSEF = auto()


class PostacPelnomocnictwa(Enum):
    ELEKTRONICZNA = auto()
    PAPIEROWA = auto()
    USTNIE_DO_PROTOKOLU = auto()


class Zakonczenie(Enum):
    # Mocodawca odwołuje, a pełnomocnik wypowiada, więc wypowiedzenie ma własny termin.
    ODWOLANIE = auto()
    WYPOWIEDZENIE = auto()


@dataclass(frozen=True, slots=True)
class DanePelnomocnictwa:
    rodzaj: RodzajPelnomocnictwa
    postac: PostacPelnomocnictwa
    awaria_systemu: bool
    # Dzień wpływu do Centralnego Rejestru przy ogólnym, a dzień zawiadomienia organu przy pozostałych.
    wplynelo: date


@dataclass(frozen=True, slots=True)
class DaneZakonczenia:
    rodzaj: RodzajPelnomocnictwa
    zakonczenie: Zakonczenie
    oswiadczono: date
    wplynelo: date
    zawodowy: bool
    zwolniony: bool


@dataclass(frozen=True, slots=True)
class Pelnomocnictwo:
    id: int
    rodzaj: RodzajPelnomocnictwa
    pelnomocnik: str
    zakres: str
    skutek_od: date
    skutek_do: date | None


@dataclass(frozen=True, slots=True)
class PokazPelnomocnictwa:
    dzien: date


@dataclass(frozen=True, slots=True)
class ListaPelnomocnictw:
    wiersze: tuple[Pelnomocnictwo, ...]


@dataclass(frozen=True, slots=True)
class DodajPelnomocnictwo:
    rodzaj: RodzajPelnomocnictwa
    postac: PostacPelnomocnictwa
    awaria_systemu: bool
    pelnomocnik: str
    identyfikator: str | None
    zawodowy: bool
    zakres: str
    wplynelo: date
    do: date | None
    numer_crpo: str | None


@dataclass(frozen=True, slots=True)
class ZakonczPelnomocnictwo:
    id: int
    zakonczenie: Zakonczenie
    oswiadczono: date
    wplynelo: date
    zwolniony: bool


@dataclass(frozen=True, slots=True)
class WycofajPelnomocnictwo:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WycofanyWpis:
    id: int
