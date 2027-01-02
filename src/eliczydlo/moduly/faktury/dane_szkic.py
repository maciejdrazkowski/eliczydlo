"""Rodzaje faktury i identyfikatora nabywcy zgodne z `CHECK` w bazie.

`rodzaj` w bazie to nazwa członka, np. `KOR_ZAL`. `nabywca_rodzaj_id` w bazie to nazwa małymi literami, np. `vat_ue`;
odczyt zamienia ją na członka. Resztę danych szkicu dopisuje kolejny krok.
"""

from __future__ import annotations

from enum import Enum, auto


class RodzajFaktury(Enum):
    VAT = auto()
    ZAL = auto()
    ROZ = auto()
    KOR = auto()
    KOR_ZAL = auto()
    KOR_ROZ = auto()


class RodzajIdNabywcy(Enum):
    NIP = auto()
    VAT_UE = auto()
    NR_ID = auto()
    BRAK_ID = auto()
