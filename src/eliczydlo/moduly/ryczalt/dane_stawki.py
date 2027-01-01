"""Klucze danych stawek ryczałtu według punktu.

Punkt 4 ma trzy klucze: limit, stawkę do limitu i stawkę nadwyżki. Nie ma więc jednego klucza, a wybiera je reguła przychodu.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from eliczydlo.moduly.ryczalt.dane import Punkt

KLUCZE_STAWEK: Mapping[Punkt, str] = MappingProxyType(
    {
        Punkt.P1: "ryczalt.stawka_1",
        Punkt.P1B: "ryczalt.stawka_1b",
        Punkt.P2: "ryczalt.stawka_2",
        Punkt.P2A: "ryczalt.stawka_2a",
        Punkt.P2B: "ryczalt.stawka_2b",
        Punkt.P3: "ryczalt.stawka_3",
        Punkt.P5: "ryczalt.stawka_5",
        Punkt.P6: "ryczalt.stawka_6",
        Punkt.P7: "ryczalt.stawka_7",
        Punkt.P8: "ryczalt.stawka_8",
        Punkt.ZBYCIE_PRAW: "ryczalt.stawka_zbycia_praw",
    }
)
