"""Operacje modułu bank: rachunki z N17-1-1. Operacje wyciągów dopisują się tu obok w swoich krokach."""

from __future__ import annotations

from eliczydlo.moduly.bank.operacje_rachunek import OPERACJE_RACHUNKU, OperacjaRachunku
from eliczydlo.moduly.bank.operacje_sprawdzenie import OPERACJE_SPRAWDZENIA, OperacjaSprawdzenia
from eliczydlo.moduly.bank.operacje_wyciag import OPERACJE_WYCIAG, OperacjaWyciagu

OPERACJE: tuple[OperacjaRachunku | OperacjaSprawdzenia | OperacjaWyciagu, ...] = (
    *OPERACJE_RACHUNKU,
    *OPERACJE_SPRAWDZENIA,
    *OPERACJE_WYCIAG,
)
