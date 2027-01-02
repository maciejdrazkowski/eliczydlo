"""Wybory i kody odmów modułu ZUS właściciela. Zbiorczy plik, który czyta `moduly/spis.py`."""

from __future__ import annotations

from eliczydlo.moduly.zus.dane_terminy import DaneChorobowego, DaneTerminu, DaneTerminuMzp, DaneZgloszenia
from eliczydlo.moduly.zus.dane_zdrowotna import DaneKwotowe, DaneZwolnienia
from eliczydlo.moduly.zus.reguly_terminy import WYBOR_CHOROBOWEGO, WYBOR_MZP, WYBOR_SKLADEK, WYBOR_ZGLOSZENIA
from eliczydlo.moduly.zus.reguly_zdrowotna import (
    ZDROWOTNA_KWOTOWA,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
)
from eliczydlo.silnik.wybor import Wybor

KODY_ODMOW: tuple[str, ...] = (
    "zus.brak_osoby_platnika",
    "zus.osoba_przy_firmie",
    "zus.mzp_nie_dla_wspolnika",
    "zus.zdrowotna_przychod_nieznany",
)

WYBORY: tuple[
    Wybor[DaneTerminu]
    | Wybor[DaneZgloszenia]
    | Wybor[DaneTerminuMzp]
    | Wybor[DaneChorobowego]
    | Wybor[DaneZwolnienia]
    | Wybor[DaneKwotowe],
    ...,
] = (
    WYBOR_SKLADEK,
    WYBOR_ZGLOSZENIA,
    WYBOR_MZP,
    WYBOR_CHOROBOWEGO,
    ZDROWOTNA_ZWOLNIENIE,
    ZDROWOTNA_ZWOLNIENIE_KWOTOWE,
    ZDROWOTNA_KWOTOWA,
)
