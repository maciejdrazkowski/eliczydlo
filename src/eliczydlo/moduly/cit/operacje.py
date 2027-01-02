"""Operacje modułu cit: składa `OPERACJE` z plików tematycznych, rejestr czyta tylko ten plik."""

from __future__ import annotations

from eliczydlo.moduly.cit.operacje_pozyczki import OPERACJE_POZYCZKI, OperacjaPozyczki
from eliczydlo.moduly.cit.operacje_rok import OPERACJE_ROK, OperacjaRok
from eliczydlo.moduly.cit.operacje_uproszczenia_tp import OPERACJE as OPERACJE_UPROSZCZEN_TP
from eliczydlo.moduly.cit.operacje_uproszczenia_tp import OperacjaUproszczen

OPERACJE: tuple[OperacjaPozyczki | OperacjaUproszczen | OperacjaRok, ...] = (
    *OPERACJE_POZYCZKI,
    *OPERACJE_UPROSZCZEN_TP,
    *OPERACJE_ROK,
)
