"""Dane kary za fakturę poza KSeF i dodatkowego zobowiązania nabywcy: wejścia reguł i polecenia operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.faktury.dane import SposobWystawienia


class Naruszenie(Enum):
    NIE_WYSTAWIONO_W_KSEF = auto()
    NIEZGODNIE_ZE_WZOREM = auto()
    NIE_PRZESLANO_W_TERMINIE = auto()


@dataclass(frozen=True, slots=True)
class DaneKary:
    naruszenie: Naruszenie
    sposob: SposobWystawienia
    # Kwoty w złotych z groszami, tak jak są na fakturze.
    podatek: Decimal
    naleznosc: Decimal
    # None, gdy decyzji jeszcze nie doręczono. Bez doręczenia termin zapłaty się nie liczy.
    doreczono_decyzje: date | None


@dataclass(frozen=True, slots=True)
class DaneSankcji:
    naruszenie: bool
    podatek: Decimal
    # Osoba fizyczna odpowiadająca karnie za ten sam czyn wyłącza dodatkowe zobowiązanie.
    odpowiada_karnie: bool


@dataclass(frozen=True, slots=True)
class PoliczKare:
    # Dzień naruszenia. Przy niedosłaniu faktury to dzień po terminie.
    dzien: date
    naruszenie: Naruszenie
    sposob: SposobWystawienia
    podatek: Decimal
    naleznosc: Decimal
    doreczono_decyzje: date | None


@dataclass(frozen=True, slots=True)
class PoliczSankcje:
    # Dzień ujęcia faktury w ewidencji.
    dzien: date
    naruszenie: bool
    podatek: Decimal
    odpowiada_karnie: bool
