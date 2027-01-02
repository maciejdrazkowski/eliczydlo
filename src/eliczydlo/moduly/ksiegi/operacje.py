"""Zbiorczy plik operacji modułu ksiąg. Spis czyta `OPERACJE` stąd, a kolejne kroki dopisują tu swoje tabele."""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.operacje_konto import OPERACJE as OPERACJE_KONTA
from eliczydlo.moduly.ksiegi.operacje_okres import OPERACJE as OPERACJE_OKRESU

OPERACJE = (*OPERACJE_OKRESU, *OPERACJE_KONTA)
