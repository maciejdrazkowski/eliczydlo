"""Dane metody kasowej PIT: wejście reguły, polecenia odczytu i zapisu oraz wynik usługi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class DaneMetodyKasowej:
    # Przychód za poprzedni rok z działalności prowadzonej samodzielnie; `None`, gdy brak wpisu.
    przychod_poprzedni: Decimal | None
    # Dzień rozpoczęcia działalności, tylko gdy zaczęto ją w tym roku.
    rozpoczecie: date | None
    # Dzień złożenia oświadczenia na ten rok; `None`, gdy go nie złożono.
    data_oswiadczenia: date | None
    # Poprzedni rok miał wynik „stosuje”, więc wybór obowiązuje także w tym roku.
    wybor_z_lat: bool
    # Dzień złożenia rezygnacji; `None`, gdy nie zrezygnowano.
    data_rezygnacji: date | None


@dataclass(frozen=True, slots=True)
class OdczytMetodyKasowej:
    rok: int


@dataclass(frozen=True, slots=True)
class ZapiszMetodeKasowa:
    rok: int
    stosuje: bool
    data_pisma: date | None
    przychod_poprzedni: Decimal | None


@dataclass(frozen=True, slots=True)
class WynikMetodyKasowej:
    rok: int
    stosuje: bool
    # Rachunek, gdy wynik liczono; `None`, gdy odpowiedź zapisano bez liczenia albo odczytano z wpisu.
    obliczenie: Obliczenie | None
