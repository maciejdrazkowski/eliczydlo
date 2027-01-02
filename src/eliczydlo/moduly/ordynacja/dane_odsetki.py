"""Dane odsetek za zwłokę: rodzaje stawki, okresy bez odsetek, wejście reguły, polecenie i wynik."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajStawki(Enum):
    PODSTAWOWA = auto()
    # Stawka obniżona to połowa podstawowej, podwyższona półtora raza (art. 56a i 56b Ordynacji).
    OBNIZONA = auto()
    PODWYZSZONA = auto()


class PowodBezOdsetek(Enum):
    # Każdy powód odpowiada jednemu punktowi art. 54 § 1 albo przepisowi wykonawczemu, który wyłącza odsetki.
    ZABEZPIECZENIE = auto()
    ODWOLANIE = auto()
    DECYZJA_ODWOLAWCZA = auto()
    ZAWIESZENIE = auto()
    DECYZJA_PIERWSZEJ_INSTANCJI = auto()
    BLAD_RACHUNKOWY = auto()
    COFNIECIE_UNIKANIA = auto()
    DLUGA_KONTROLA = auto()
    KOREKTA_ORGANU = auto()
    WPLATA_PO_AKCEPTACJI = auto()
    PO_PODANIU_O_UMORZENIE = auto()
    PO_PODANIU_O_RATY = auto()


@dataclass(frozen=True, slots=True)
class OkresBezOdsetek:
    okres: Okres
    powod: PowodBezOdsetek


@dataclass(frozen=True, slots=True)
class DaneOdsetek:
    # Okresy składa usługa, więc reguła dostaje już rozłączne dni, za które odsetki się należą.
    kwota: Decimal
    okresy: tuple[Okres, ...]
    zaplata: date
    rodzaj: RodzajStawki
    surowe_wczesniej: Decimal
    odsetki_wczesniej: Decimal


@dataclass(frozen=True, slots=True)
class PoliczOdsetki:
    kwota: Decimal
    termin: date
    zaplata: date
    rodzaj: RodzajStawki
    # Pole nieobowiązkowe musi mieć wartość domyślną, inaczej wejście wymaga go bez względu na `nieobowiazkowe`.
    bez_odsetek: tuple[OkresBezOdsetek, ...] = ()


@dataclass(frozen=True, slots=True)
class WynikOdsetek:
    odsetki_surowe: Decimal
    odsetki_naliczone: Decimal
    odsetki: Decimal
