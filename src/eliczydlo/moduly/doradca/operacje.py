"""Operacje modułu doradca: „Sprawdź pomysł” i „Zmiany w prawie”. Karty są tylko do czytania i nie mają operacji."""

from __future__ import annotations

from eliczydlo.moduly.doradca.operacje_pomysly import OPERACJE as OPERACJE_POMYSLOW
from eliczydlo.moduly.doradca.operacje_pomysly import OperacjaPomyslow
from eliczydlo.moduly.doradca.operacje_zmiany import OPERACJE as OPERACJE_ZMIANY
from eliczydlo.moduly.doradca.operacje_zmiany import OperacjaZmian

OPERACJE: tuple[OperacjaPomyslow | OperacjaZmian, ...] = (*OPERACJE_POMYSLOW, *OPERACJE_ZMIANY)
