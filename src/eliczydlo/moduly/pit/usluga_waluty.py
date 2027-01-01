"""Usługi walutowe PIT bez zapisu: przeliczenie i różnica kursowa liczone tym samym wyborem co silnik."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_waluty import DanePrzeliczenia, DaneRoznicyKursowej
from eliczydlo.moduly.pit.reguly_waluty import PRZELICZENIE_WALUTY, ROZNICA_KURSOWA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def przeliczenie_waluty(k: Kontekst, dane: DanePrzeliczenia, na_dzien: date) -> Obliczenie:
    # Cechy bierze się z firmy na dzień zdarzenia, a usługa niczego nie zapisuje, więc może działać przy doradcy.
    return policz(PRZELICZENIE_WALUTY, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def roznica_kursowa(k: Kontekst, dane: DaneRoznicyKursowej, na_dzien: date) -> Obliczenie:
    return policz(ROZNICA_KURSOWA, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)
