"""Operacje modułu ryczałt. Składa je ze zbiorczych plików `operacje_<temat>.py`, bez skanowania katalogu."""

from __future__ import annotations

from eliczydlo.moduly.ryczalt.operacje_odliczenia import OPERACJE_ODLICZENIA, OperacjaOdliczen

OPERACJE: tuple[OperacjaOdliczen, ...] = OPERACJE_ODLICZENIA
