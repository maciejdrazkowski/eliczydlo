"""Usługa informacji o grupie podmiotów (CbCR) i informacji o schemacie podatkowym (MDR): obowiązek i termin.

Usługa niczego nie zapisuje. Rejestr MDR prowadzi moduł ordynacja, który woła `schemat_podatkowy`.
"""

from __future__ import annotations

from eliczydlo.moduly.cit.dane_raportowanie import DaneCbcr, DaneMdr, najwczesniejsze_zdarzenie
from eliczydlo.moduly.cit.reguly_raportowanie import WYBOR_CBCR, WYBOR_SCHEMATU, brak_zdarzenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def informacja_o_grupie(k: Kontekst, dane: DaneCbcr) -> Obliczenie:
    """Obowiązek informacji o grupie podmiotów i jej termin za rok sprawozdawczy. Cechy firmy bierze z końca roku."""
    dzien = dane.koniec_roku_sprawozdawczy
    return policz(WYBOR_CBCR, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def schemat_podatkowy(k: Kontekst, dane: DaneMdr) -> Obliczenie:
    """Obowiązek informacji o schemacie podatkowym i jej termin. Cechy firmy bierze z najwcześniejszego zdarzenia."""
    dzien = najwczesniejsze_zdarzenie(dane)
    if dzien is None:
        raise brak_zdarzenia()
    return policz(WYBOR_SCHEMATU, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
