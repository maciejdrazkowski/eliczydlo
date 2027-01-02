"""Operacje modułu doradca: „Sprawdź pomysł”. Karty są tylko do czytania i nie mają operacji."""

from __future__ import annotations

from eliczydlo.moduly.doradca.operacje_pomysly import OPERACJE as OPERACJE_POMYSLOW
from eliczydlo.moduly.doradca.operacje_pomysly import OperacjaPomyslow

OPERACJE: tuple[OperacjaPomyslow, ...] = (*OPERACJE_POMYSLOW,)
