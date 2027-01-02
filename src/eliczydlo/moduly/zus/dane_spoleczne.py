"""Dane składek społecznych za miesiąc: wejścia reguł składek właściciela i wynik jednego miesiąca."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, StrEnum

from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class RodzajPodstawy(Enum):
    PELNA = "pelna"
    PREFERENCYJNA = "preferencyjna"
    MZP = "maly_zus_plus"


class Finansuje(StrEnum):
    UBEZPIECZONY = "ubezpieczony"
    PROWADZACY_DZIALALNOSC = "prowadzacy_dzialalnosc"


@dataclass(frozen=True, slots=True)
class DaneStopyWypadkowej:
    liczba_ubezpieczonych: int | None
    stopa_z_zus: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneCzesciMiesiaca:
    podstawa: Decimal
    dni_miesiaca: int
    dni_podstawy: int


@dataclass(frozen=True, slots=True)
class DanePodstawy:
    rodzaj: RodzajPodstawy
    miesiac: Okres
    dni_podlegania: int
    dni_niezdolnosci: int
    podstawa_zadeklarowana: Decimal | None
    podstawa_mzp: Decimal | None
    zwolniony: bool


@dataclass(frozen=True, slots=True)
class DaneSkladek:
    # `None` tylko, gdy miesiąc nie ma żadnego okna podlegania; wtedy składki są zerowe.
    tytul: RodzajTytulu | None
    podstawa: DanePodstawy
    er: bool
    chorobowe: bool
    wypadkowe: bool
    stopa_wypadkowa: DaneStopyWypadkowej
    podstawy_er_od_poczatku_roku: Decimal


@dataclass(frozen=True, slots=True)
class SkladkiMiesiaca:
    miesiac: Okres
    obliczenie: Obliczenie | None
    reczna: Decimal | None

    def __post_init__(self) -> None:
        # Miesiąc ma albo obliczenie, albo kwotę wpisaną ręcznie. Obie naraz albo żadna to błąd programu.
        if (self.obliczenie is None) == (self.reczna is None):
            raise ValueError("Miesiąc składek ma dokładnie jedno: obliczenie albo kwotę ręczną.")
