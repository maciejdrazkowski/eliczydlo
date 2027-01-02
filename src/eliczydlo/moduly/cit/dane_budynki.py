"""Dane podatku od przychodów z budynków: budynek, miesięczny zapis, odpowiedzi roku i wyniki odczytu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class Budynek:
    nazwa: str
    # Wartość początkowa z ewidencji na dzień określony w art. 24b ust. 3.
    wartosc_poczatkowa: Decimal
    powierzchnia: Decimal
    powierzchnia_oddana: Decimal
    powierzchnia_spoleczna: Decimal
    zwolniony_program: bool


@dataclass(frozen=True, slots=True)
class DaneBudynki:
    koniec_miesiaca: date
    budynki: tuple[Budynek, ...]
    przychody_powiazanych: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszBudynki:
    miesiac: Okres
    budynki: tuple[Budynek, ...]
    przychody_powiazanych: Decimal


@dataclass(frozen=True, slots=True)
class OdpowiedziBudynki:
    sa_budynki: bool


# Przychody podmiotów powiązanych trzymane za miesiąc. Brak wpisu to 0, bo ustawa mówi o zerze, gdy ich nie ma.
@dataclass(frozen=True, slots=True)
class PrzychodyBudynkow:
    przychody_powiazanych: Decimal | None


@dataclass(frozen=True, slots=True)
class BudynkiRoku:
    nalezne: Decimal
    zaplacone: Decimal


@dataclass(frozen=True, slots=True)
class OdpowiedzNaBudynki:
    rok: date
    sa_budynki: bool


@dataclass(frozen=True, slots=True)
class ZapisaneBudynki:
    miesiac: Okres
    liczba: int


@dataclass(frozen=True, slots=True)
class ZapisanaOdpowiedz:
    rok: Okres
    sa_budynki: bool


@dataclass(frozen=True, slots=True)
class PokazBudynki:
    miesiac: Okres


@dataclass(frozen=True, slots=True)
class ListaBudynkow:
    wiersze: tuple[Budynek, ...]
