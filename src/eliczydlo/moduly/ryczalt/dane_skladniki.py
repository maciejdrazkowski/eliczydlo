"""Typy zbycia składnika majątku w ryczałcie: rodzaj, grupa i dane z formularza.

Wartości są zapisane wprost, bo trafiają do śladu obliczenia i do pól formularza.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class RodzajSkladnika(Enum):
    RUCHOMY = "ruchomy"
    # Grunt i użytkowanie wieczyste bez związku z budynkiem albo lokalem mieszkalnym liczą się jak prawa majątkowe.
    PRAWO_LUB_NIERUCHOMOSC = "prawo_lub_nieruchomosc"
    # Grunt i użytkowanie wieczyste związane z budynkiem albo lokalem mieszkalnym mają osobne zasady.
    MIESZKALNY = "mieszkalny"


class GrupaSkladnika(Enum):
    SRODEK_TRWALY = "srodek_trwaly"
    NISKOCENNY = "niskocenny"
    KROTKOTRWALY = "krotkotrwaly"
    SPOLDZIELCZE_UZYTKOWE = "spoldzielcze_uzytkowe"
    PO_LEASINGU = "po_leasingu"


@dataclass(frozen=True, slots=True)
class DaneZbycia:
    rodzaj: RodzajSkladnika
    grupa: GrupaSkladnika
    przychod: Decimal
    wartosc_poczatkowa: Decimal | None
    wycofano: date | None
    nabyto: date | None
