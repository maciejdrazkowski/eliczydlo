"""Usługa korekty dokumentów ZUS: zdejmuje znak różnicy przed regułą, która liczy wartość bezwzględną."""

from __future__ import annotations

from dataclasses import replace

from eliczydlo.moduly.zus.dane_korekta import DaneKorekty
from eliczydlo.moduly.zus.reguly_korekta import WYBOR_KOREKTY
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def korekta_dokumentow(k: Kontekst, dane: DaneKorekty) -> Obliczenie:
    # Zwiększenie i zmniejszenie podstawy o tę samą kwotę podlegają tym samym progom, więc znak nie zmienia wyniku.
    bez_znaku = dane if dane.roznica_podstawy is None else replace(dane, roznica_podstawy=abs(dane.roznica_podstawy))
    return policz(
        WYBOR_KOREKTY,
        bez_znaku,
        cechy=k.firma.na_dzien(dane.dzien),
        na_dzien=dane.dzien,
        przepisy=k.przepisy,
    )
