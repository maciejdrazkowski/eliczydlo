"""Usługa należności ZUS: przedawnienie składek i zwrot składek. Czyta przepisy, niczego nie zapisuje."""

from __future__ import annotations

from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu
from eliczydlo.moduly.zus.reguly_naleznosci import WYBOR_PRZEDAWNIENIA, WYBOR_ZWROTU
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def przedawnienie_skladek(k: Kontekst, dane: DanePrzedawnienia) -> Obliczenie:
    dzien = dane.na_dzien
    return policz(WYBOR_PRZEDAWNIENIA, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def zwrot_skladek(k: Kontekst, dane: DaneZwrotu) -> Obliczenie:
    dzien = dane.na_dzien
    return policz(WYBOR_ZWROTU, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
