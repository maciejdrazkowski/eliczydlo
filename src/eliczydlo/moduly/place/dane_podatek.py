"""Dane podatku od wypłaty: rodzaj podatku, ryczałt 12 % i zaliczka na PIT według skali z progiem."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.place.dane_umowa import RodzajUmowy


class WspolneRozliczenie(Enum):
    # Bez wspólnego rozliczenia etat korzysta z progu.
    # Przy obu wariantach wspólnego rozliczenia liczy się 12 % od całości.
    BRAK = auto()
    DO_PROGU = auto()
    PONAD_PROG = auto()


@dataclass(frozen=True, slots=True)
class DaneRodzaju:
    rodzaj: RodzajUmowy
    prawa_autorskie: bool
    pracownik_platnika: bool
    # Brak kwoty jest odpowiedzią tylko wtedy, gdy umowa nie określa należności (`naleznosc_nieokreslona`).
    naleznosc_umowy: Decimal | None
    naleznosc_nieokreslona: bool
    w_ramach_dzialalnosci: bool


@dataclass(frozen=True, slots=True)
class DaneRyczaltu:
    przychod: Decimal


@dataclass(frozen=True, slots=True)
class DaneZaliczki:
    rodzaj: RodzajUmowy
    w_ramach_dzialalnosci: bool
    # Wynik kosztów i zasiłków po zwolnieniu. Wpłata PPK pracodawcy jest już w tej kwocie.
    przychod_opodatkowany: Decimal
    koszty: Decimal
    skladki_opodatkowane: Decimal
    # Dochód etatu i zasiłków z wcześniejszych wypłat roku u tego płatnika.
    dochod_w_roku: Decimal
    # Dochód ze wszystkich umów z zaliczką u tego płatnika w roku.
    dochod_31c_w_roku: Decimal
    # None oznacza brak oświadczenia PIT-2, wtedy nie ma pomniejszenia z kwoty zmniejszającej.
    platnikow_pit2: int | None
    # Pomniejszenie już zastosowane tej osobie w miesiącu, ze wszystkich umów.
    pomniejszenie_w_miesiacu: Decimal
    wniosek_31c: bool
    wspolne: WspolneRozliczenie
