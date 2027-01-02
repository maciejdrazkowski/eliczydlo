"""Usługa oprocentowania nadpłaty: liczy termin zwrotu i oprocentowanie bez zapisu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_oprocentowanie import DaneOprocentowania
from eliczydlo.moduly.ordynacja.reguly_oprocentowanie import OPROCENTOWANIE
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def dzien_liczenia(d: DaneOprocentowania) -> date:
    # Bez dnia zwrotu liczy się od pierwszego podanego dnia: wniosku, początku terminu albo powstania.
    return d.zwrot or d.wniosek or d.poczatek_terminu or d.powstanie


def oprocentowanie_nadplaty(k: Kontekst, d: DaneOprocentowania) -> Obliczenie:
    dzien = dzien_liczenia(d)
    return policz(OPROCENTOWANIE, d, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
