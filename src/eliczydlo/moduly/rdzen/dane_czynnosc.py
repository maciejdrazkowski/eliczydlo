"""Dane czynności w zawieszeniu i po końcu działalności: stany firmy, rodzaje czynności i wejście operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class StanDzialalnosci(Enum):
    PRZED_ROZPOCZECIEM = auto()
    DZIALA = auto()
    ZAWIESZONA = auto()
    ZAKONCZONA = auto()


class CzynnoscFirmy(Enum):
    BIEZACA_SPRZEDAZ = auto()
    ZABEZPIECZENIE_ZRODLA = auto()
    NALEZNOSC_SPRZED = auto()
    ZOBOWIAZANIE_SPRZED = auto()
    ZBYCIE_SRODKA = auto()
    PRZYCHOD_FINANSOWY = auto()
    OBOWIAZEK_USTAWOWY = auto()


@dataclass(frozen=True, slots=True)
class DaneCzynnosci:
    """Wejście reguły: stan firmy w dniu czynności i rodzaj czynności."""

    stan: StanDzialalnosci
    czynnosc: CzynnoscFirmy


@dataclass(frozen=True, slots=True)
class SprawdzCzynnosc:
    """Polecenie operacji: czy wolno wykonać czynność w tym dniu."""

    czynnosc: CzynnoscFirmy
    dzien: date
