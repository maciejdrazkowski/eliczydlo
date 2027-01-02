"""Dane wydruków ksiąg: rodzaj księgi, postać pliku, wiersze do sum i strony.

Kwoty są w `Decimal` w złotych. Strona niesie sumy przeniesienia, które liczy `usluga_wydruk`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajKsiegi(Enum):
    DZIENNIK = auto()
    KSIEGA_GLOWNA = auto()
    ZESTAWIENIE = auto()
    SALDA_POMOCNICZE = auto()


class PostacWydruku(Enum):
    HTML = auto()
    CSV = auto()


@dataclass(frozen=True, slots=True)
class WydrukKsiegi:
    rodzaj: RodzajKsiegi
    okres: Okres
    postac: PostacWydruku


@dataclass(frozen=True, slots=True)
class WierszWydruku:
    """Wiersz tabeli z komórkami do druku i kwotami, które wchodzą do sum stron."""

    komorki: tuple[str, ...]
    wn: Decimal
    ma: Decimal


@dataclass(frozen=True, slots=True)
class StronaWydruku:
    numer: int
    wiersze: tuple[tuple[str, ...], ...]
    z_przeniesienia_wn: Decimal
    z_przeniesienia_ma: Decimal
    do_przeniesienia_wn: Decimal
    do_przeniesienia_ma: Decimal
    ostatnia: bool
