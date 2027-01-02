"""Dane wyboru formy opodatkowania: źródło dochodu, oświadczenia roku i pierwszy przychód w roku.

Oświadczenia i ich daty czyta usługa z rdzenia, a forma poprzedniego roku idzie z cech firmy na koniec tamtego roku.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, StrEnum, auto


class ZrodloDochodu(Enum):
    DZIALALNOSC = auto()
    DZIALY_SPECJALNE = auto()


class RodzajOswiadczenia(StrEnum):
    LINIOWY = "liniowy"
    REZYGNACJA_Z_LINIOWEGO = "rezygnacja_z_liniowego"
    RYCZALT = "ryczalt"
    REZYGNACJA_Z_RYCZALTU = "rezygnacja_z_ryczaltu"


class FormaPit(Enum):
    SKALA = auto()
    LINIOWY = auto()
    RYCZALT = auto()


@dataclass(frozen=True, slots=True)
class Oswiadczenie:
    rodzaj: RodzajOswiadczenia
    zlozono: date


@dataclass(frozen=True, slots=True)
class DaneFormy:
    rok: int
    zrodlo: ZrodloDochodu
    # Brak poprzedniej formy znaczy pierwszy rok, bo wtedy obowiązuje skala.
    forma_poprzedniego_roku: FormaPit | None
    # Dzień pierwszego przychodu w roku wyznacza termin. Brak przychodu znaczy, że każde oświadczenie jest w terminie.
    pierwszy_przychod: date | None
    oswiadczenia: tuple[Oswiadczenie, ...]
    # Data utraty podatku liniowego z przychodów od pracodawcy, art. 9a ust. 3.
    usluga_dla_pracodawcy: date | None
