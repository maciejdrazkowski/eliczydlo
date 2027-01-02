"""Dane kosztu prac rozwojowych PIT: sposób rozliczenia, kwota, dzień poniesienia i wejścia poszczególnych sposobów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class SposobRozwojowych(Enum):
    W_MIESIACU = auto()
    ROWNE_CZESCI = auto()
    PO_ZAKONCZENIU = auto()
    AMORTYZACJA = auto()


@dataclass(frozen=True, slots=True)
class DaneKosztuRozwojowego:
    sposob: SposobRozwojowych
    kwota: Decimal
    data_poniesienia: date
    # Tylko ROWNE_CZESCI: liczba miesięcy, na które rozkłada się koszt. None znaczy brak odpowiedzi.
    liczba_miesiecy: int | None
    # Tylko PO_ZAKONCZENIU: None znaczy, że prace jeszcze trwają, więc koszt nie wchodzi w żaden miesiąc.
    data_zakonczenia: date | None
