"""Koszt podatkowy płac dla miesiąca należności: liczy dzień kosztu według formy firmy na koniec miesiąca."""

from __future__ import annotations

from eliczydlo.moduly.place.dane_koszt_plac import DaneKosztuPlac
from eliczydlo.moduly.place.reguly_koszt_plac import WYBOR_KOSZT_PLAC
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def koszt_plac(k: Kontekst, d: DaneKosztuPlac, miesiac: Okres) -> Obliczenie:
    # Należność przypada na miesiąc, więc cechy firmy bierze się z jego ostatniego dnia.
    na_dzien = miesiac.do
    return policz(WYBOR_KOSZT_PLAC, d, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)
