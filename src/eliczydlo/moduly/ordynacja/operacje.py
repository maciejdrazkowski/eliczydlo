"""Operacje ordynacji podatkowej: składa `OPERACJE` z plików tematycznych, rejestr czyta tylko ten plik."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.operacje_postepowania import OPERACJE as OPERACJE_POSTEPOWANIA
from eliczydlo.moduly.ordynacja.operacje_odsetki import OPERACJE_ODSETKI, OperacjaOdsetki
from eliczydlo.moduly.ordynacja.operacje_postepowania import OperacjaPostepowania
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OPERACJE as OPERACJE_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OperacjaSprawozdania
from eliczydlo.moduly.ordynacja.operacje_terminy import OPERACJE as OPERACJE_TERMINOW
from eliczydlo.moduly.ordynacja.operacje_terminy import OperacjaTerminow

OPERACJE: tuple[OperacjaPostepowania | OperacjaOdsetki | OperacjaSprawozdania | OperacjaTerminow, ...] = (
    *OPERACJE_POSTEPOWANIA,
    *OPERACJE_ODSETKI,
    *OPERACJE_SPRAWOZDANIA,
    *OPERACJE_TERMINOW,
)
