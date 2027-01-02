"""Wybory reguł KPiR, składane z części tematycznych. Funkcje publiczne są w `usluga_<temat>`."""

from __future__ import annotations

from eliczydlo.moduly.kpir import reguly_wycena
from eliczydlo.moduly.kpir.dane_obowiazek import DaneBledow, DaneObowiazkuJpk
from eliczydlo.moduly.kpir.dane_wycena import DaneWartosciSpisu, DaneWskaznika, DaneWycenyPozycji
from eliczydlo.moduly.kpir.reguly_obowiazek import WYBOR_BLEDOW, WYBOR_OBOWIAZEK
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneObowiazkuJpk] | Wybor[DaneBledow] | Wybor[DaneWycenyPozycji] | Wybor[DaneWskaznika]
    | Wybor[DaneWartosciSpisu], ...,
] = (
    WYBOR_OBOWIAZEK,
    WYBOR_BLEDOW,
    reguly_wycena.WYBOR_WYCENY_POZYCJI,
    reguly_wycena.WYBOR_WSKAZNIKA_UBOCZNYCH,
    reguly_wycena.WYBOR_WARTOSCI_SPISU,
)
KODY_ODMOW: tuple[str, ...] = reguly_wycena.KODY_ODMOW
