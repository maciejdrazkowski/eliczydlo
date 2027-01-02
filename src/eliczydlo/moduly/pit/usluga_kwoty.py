"""Usługa podatku rocznego bez zapisu: doradca liczy ten sam podatek dla cech, które wskazuje wołający."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_wspolne import DaneWspolne
from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY
from eliczydlo.moduly.pit.reguly_wspolne_rozliczenie import PODATEK_ROCZNY_WSPOLNY
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def podatek_od_danych(k: Kontekst, d: DanePodatku, *, cechy: Cechy, dzien: date) -> Obliczenie:
    # Cechy i dzień podaje wołający, bo doradca porównuje formy, których firma użytkownika może nie mieć.
    return policz(PODATEK_ROCZNY, d, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)


def podatek_wspolny_od_danych(k: Kontekst, d: DaneWspolne, *, cechy: Cechy, dzien: date) -> Obliczenie:
    # Doradca liczy wspólne rozliczenie bez sprawdzania prawa do niego, bo prawo ocenia zeznanie.
    return policz(PODATEK_ROCZNY_WSPOLNY, d, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
