"""Usługa czynnego żalu, progu wykroczenia i widełek kary: liczy wynik bez zapisu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_czynny_zal import DaneCzynnegoZalu, DaneProguKks, DaneWidelek
from eliczydlo.moduly.ordynacja.reguly_czynny_zal import CZYNNY_ZAL, PROG_WYKROCZENIA, WIDELKI_KARY
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def czynny_zal(k: Kontekst, d: DaneCzynnegoZalu) -> Obliczenie:
    return policz(CZYNNY_ZAL, d, cechy=k.firma.na_dzien(d.dzien), na_dzien=d.dzien, przepisy=k.przepisy)


def prog_wykroczenia(k: Kontekst, d: DaneProguKks) -> Obliczenie:
    return policz(
        PROG_WYKROCZENIA, d, cechy=k.firma.na_dzien(d.dzien_czynu), na_dzien=d.dzien_czynu, przepisy=k.przepisy,
    )


def widelki_kary(k: Kontekst, dzien_czynu: date) -> Obliczenie:
    return policz(
        WIDELKI_KARY,
        DaneWidelek(dzien_czynu=dzien_czynu),
        cechy=k.firma.na_dzien(dzien_czynu),
        na_dzien=dzien_czynu,
        przepisy=k.przepisy,
    )
