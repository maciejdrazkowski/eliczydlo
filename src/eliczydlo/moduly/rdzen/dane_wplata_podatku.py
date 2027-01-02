"""Kształty wpłaty podatku: rodzaje z formularza, polecenie zapisu i wynik z numerem do cofnięcia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu
from eliczydlo.silnik.okres import Okres


class PodatekWplaty(Enum):
    PIT_ZALICZKA = auto()
    PIT_ROCZNY = auto()
    RYCZALT = auto()
    RYCZALT_ROCZNY = auto()
    VAT = auto()
    PIT4 = auto()
    PIT8AR = auto()
    PIT_DANINA = auto()
    PIT_ZALICZKA_ODSETKI = auto()
    SRODOWISKO = auto()


@dataclass(frozen=True, slots=True)
class ZapiszWplatePodatku:
    rodzaj: PodatekWplaty
    okres: Okres
    data: date
    kwota: Decimal
    zwrot: bool
    wspolnik_id: str | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class ZapisanaWplata:
    id: int
    tabela: TabelaWpisu
    rodzaj: PodatekWplaty
    okres: str
    kwota: Decimal
