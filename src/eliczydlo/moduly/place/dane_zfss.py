"""Dane ZFŚS: sposób tworzenia funduszu, dane roku do odpisu, polecenia zapisu i odczytu odpisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class TworzenieZfss(Enum):
    Z_MOCY_USTAWY_ALBO_BRAK = auto()
    WNIOSEK_ZWIAZKU = auto()
    DOBROWOLNE = auto()
    WYLACZONE_UKLADEM_LUB_REGULAMINEM = auto()


@dataclass(frozen=True, slots=True)
class DaneZfss:
    """Wejście reguły `place.zfss` na 1 stycznia roku odpisu."""

    etaty_1_stycznia: Decimal
    sposob: TworzenieZfss
    przecietna_zwykla: Decimal
    przecietna_szczegolna: Decimal
    niepelnosprawni_do_zwiekszenia: Decimal


@dataclass(frozen=True, slots=True)
class PoliczZfss:
    """Polecenie odpisu za rok. Liczby przeciętnej zatrudnionych podaje wołający, a etaty bierze usługa."""

    rok: int
    sposob: TworzenieZfss
    przecietna_zwykla: Decimal
    przecietna_szczegolna: Decimal
    niepelnosprawni_do_zwiekszenia: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszZfss:
    """Zapis funduszu: czy dobrowolny od dnia `od` oraz trzy liczby roku `rok`."""

    rok: int
    od: date
    dobrowolny: bool
    przecietna_zwykla: Decimal
    przecietna_szczegolna: Decimal
    niepelnosprawni_do_zwiekszenia: Decimal


@dataclass(frozen=True, slots=True)
class ZapisanyZfss:
    rok: int
    dobrowolny: bool


@dataclass(frozen=True, slots=True)
class PokazZfss:
    rok: int


@dataclass(frozen=True, slots=True)
class WynikZfss:
    """Odpis za rok. `obliczenie` jest pusty, gdy fundusz nie tworzy wiersza za ten rok (poniżej progu bez zapisu)."""

    rok: int
    obliczenie: Obliczenie | None
