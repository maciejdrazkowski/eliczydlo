"""Dane do składki zdrowotnej właściciela: zwolnienia z art. 82 ust. 8 do 9b i składka kwotowa z art. 81 ust. 2ya i 2za."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class StopienNiepelnosprawnosci(Enum):
    BRAK = auto()
    LEKKI = auto()
    UMIARKOWANY = auto()
    ZNACZNY = auto()


@dataclass(frozen=True, slots=True)
class DaneZwolnienia:
    miesiac: Okres
    # Emerytura albo renta za miesiąc. Brak pobierania to `None`, bo wtedy warunek art. 82 ust. 8 nie dotyczy osoby.
    swiadczenie: Decimal | None
    # Stopień obowiązuje przez cały miesiąc, więc jeden wpis wystarcza.
    stopien: StopienNiepelnosprawnosci
    # Zasiłek macierzyński miesięcznie. `None` znaczy, że zasiłku nie pobiera.
    zasilek: Decimal | None
    # Podstawa składek społecznych z etatu. `None` znaczy, że osoba nie jest pracownikiem.
    podstawa_etatu: Decimal | None
    # Przychód z działalności w tym miesiącu. `None` znaczy, że nie wiadomo, więc nie da się ocenić zwolnienia.
    przychod: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneKwotowe:
    miesiac: Okres
    # Wynik zwolnienia z zasiłkiem: gdy `True`, składka kwotowa się nie liczy, a `powod_zwolnienia` trafia do wyniku.
    zwolniony: bool
    powod_zwolnienia: str
