"""Dane obowiązku przesłania księgi i granicy błędów: wejścia usługi, wejścia reguł i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneObowiazkuJpk:
    """Wejście reguły. `jpk_v7m` to czy w którymkolwiek miesiącu roku był obowiązek miesięcznego JPK_V7M."""

    poczatek_roku: date
    jpk_v7m: bool


@dataclass(frozen=True, slots=True)
class DaneBledow:
    """Wejście reguły granicy błędów. Suma wartości bezwzględnych błędów, nie ich saldo."""

    przychod_ksiegi: Decimal
    bledy: Decimal


@dataclass(frozen=True, slots=True)
class SprawdzObowiazek:
    """Polecenie odczytu obowiązku za rok podatkowy."""

    rok: int


@dataclass(frozen=True, slots=True)
class SprawdzBledy:
    """Polecenie odczytu granicy błędów za rok podatkowy."""

    rok: int
    przychod_ksiegi: Decimal
    bledy: Decimal


@dataclass(frozen=True, slots=True)
class WynikObowiazku:
    """`obowiazek` to None, gdy nie wiadomo, czy był JPK_V7M, bo sprawdzenie VAT odmówiło."""

    obowiazek: bool | None
    termin: date | None
    uwaga: str | None


@dataclass(frozen=True, slots=True)
class WynikBledow:
    granica: Decimal
    w_granicy: bool


@dataclass(frozen=True, slots=True)
class KartaObowiazku:
    """Wynik odczytu z rokiem. Zdanie karty pokazuje rok, a sam `WynikObowiazku` go nie niesie."""

    rok: int
    wynik: WynikObowiazku
