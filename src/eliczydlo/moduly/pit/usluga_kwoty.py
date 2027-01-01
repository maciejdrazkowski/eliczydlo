"""Usługa podatku rocznego bez zapisu: doradca liczy ten sam podatek dla cech, które wskazuje wołający."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def podatek_od_danych(k: Kontekst, d: DanePodatku, *, cechy: Cechy, dzien: date) -> Obliczenie:
    # Cechy i dzień podaje wołający, bo doradca porównuje formy, których firma użytkownika może nie mieć.
    return policz(PODATEK_ROCZNY, d, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
