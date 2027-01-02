"""Operacje modułu bank: rachunki z N17-1-1. Operacje wyciągów dopisują się tu obok w swoich krokach."""

from __future__ import annotations

from eliczydlo.moduly.bank.operacje_rachunek import OPERACJE_RACHUNKU, OperacjaRachunku

OPERACJE: tuple[OperacjaRachunku, ...] = OPERACJE_RACHUNKU
