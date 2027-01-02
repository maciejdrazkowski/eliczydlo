"""Usługa zwrotu nadpłaty: liczy termin zwrotu bez zapisu, na podstawie dat i sposobu złożenia zeznania."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_nadplata import DaneZwrotu
from eliczydlo.moduly.ordynacja.reguly_nadplata import ZWROT_NADPLATY_PIT
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def zwrot_nadplaty(k: Kontekst, d: DaneZwrotu) -> Obliczenie:
    return policz(
        ZWROT_NADPLATY_PIT,
        d,
        cechy=k.firma.na_dzien(d.uznane_za_zlozone),
        na_dzien=d.uznane_za_zlozone,
        przepisy=k.przepisy,
    )
