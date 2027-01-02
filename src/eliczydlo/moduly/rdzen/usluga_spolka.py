"""Usługa spółki z o.o.: czy czynność dotyczy spółki z o.o. w danym dniu. Wspólna dla zawiązania i pozostałych kroków spółki."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.reguly_zawiazanie import W_ZOO
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.wybor import Dostepnosc


def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    return W_ZOO.dostepnosc(k.firma.na_dzien(dzien), dzien)
