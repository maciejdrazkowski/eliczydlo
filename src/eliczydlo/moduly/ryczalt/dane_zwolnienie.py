"""Dane zwolnienia przychodów ryczałtu z art. 21 ust. 1 pkt 148 i 152 do 154 PIT.

Kwoty narastająco i wagi podaje usługa rozliczenia okresu. Reguła nie czyta ewidencji ani bazy.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class DaneZwolnienia:
    okres: Okres
    czesci: tuple[CzescRyczaltu, ...]
    # Zwolnione od 1 stycznia do końca okresu. Kwota jest już po zmniejszeniach z ewidencji.
    zwolnione_narastajaco: Decimal
    # Ta sama kwota na koniec poprzedniego okresu roku. W styczniu, w I kwartale i w rocznym okresie wynosi zero.
    zwolnione_wczesniej: Decimal
    # Przychód części, który mógł być zwolniony. Kolejność jak w `czesci`. Części z najmu mają zero.
    wagi: tuple[Decimal, ...]
