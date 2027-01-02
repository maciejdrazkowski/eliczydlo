"""Usługa zachowania terminu przy piśmie: liczy, czy pismo zdążyło przed terminem, bez zapisu."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import ZACHOWANIE_TERMINU
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def zachowanie_terminu(k: Kontekst, d: DanePisma) -> Obliczenie:
    return policz(ZACHOWANIE_TERMINU, d, cechy=k.firma.na_dzien(d.termin), na_dzien=d.termin, przepisy=k.przepisy)
