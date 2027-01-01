"""Dane kosztu PIT: rodzaj kosztu, wejścia reguły roku kosztu, części kosztu i odpowiedź o rozliczeniu memoriałowym."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajKosztu(Enum):
    BEZPOSREDNI = auto()
    POSREDNI = auto()
    ZANIECHANA_INWESTYCJA = auto()


@dataclass(frozen=True, slots=True)
class DaneKosztu:
    rodzaj: RodzajKosztu
    # Wydatek bez związku z przychodem nie jest kosztem uzyskania przychodów, bo art. 22 ust. 1 wymaga tego związku.
    w_celu_przychodu: bool
    kwota: Decimal
    # Rok, o który część pytamy. Usługa części podstawia kolejne lata, a reguła liczy koszt tego roku.
    rok: int
    # Tylko KPiR: firma stale rozdziela koszty na lata (art. 22 ust. 6). None znaczy brak odpowiedzi.
    rozliczenie_memorialowe: bool | None
    # Koszt bezpośredni odnosi się do przychodu tego roku.
    rok_przychodu: int | None
    # Złożenie zeznania w KPiR albo sporządzenie sprawozdania w księgach. None znaczy, że jeszcze nie nastąpiło.
    data_zamkniecia: date | None
    # Czas, którego dotyczy koszt pośredni. None znaczy, że koszt nie dotyczy okresu.
    okres: Okres | None
    # Zbycie albo likwidacja inwestycji. None znaczy, że jeszcze nie nastąpiły.
    data_zbycia_inwestycji: date | None


@dataclass(frozen=True, slots=True)
class CzescKosztu:
    # Numer części, od 1.
    czesc: int
    data: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszRozliczenieKosztow:
    rok: int
    memorialowe: bool
