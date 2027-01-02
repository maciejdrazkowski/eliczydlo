"""Dane obowiązków: opłata za korzystanie ze środowiska, gotówka, PKD i opłata za pełnomocnictwo.

Polecenia operacji i dane wejściowe reguł. Kwoty są w `Decimal`, a wybory w enumach.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajKorzystania(Enum):
    GAZY_I_PYLY = auto()
    UPRAWNIENIA_DO_EMISJI = auto()
    SKLADOWANIE_ODPADOW = auto()


@dataclass(frozen=True, slots=True)
class OplataRodzaju:
    rodzaj: RodzajKorzystania
    # Kwota roczna według stawek roku korzystania.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DaneSrodowiska:
    oplaty: tuple[OplataRodzaju, ...]
    # None znaczy, że sejmik nie podwyższył progu.
    prog_uchwaly: Decimal | None


@dataclass(frozen=True, slots=True)
class SprawdzSrodowisko:
    rok: int
    oplaty: tuple[OplataRodzaju, ...]
    prog_uchwaly: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapiszZlozenieSrodowiska:
    rok: int
    dzien_zlozenia: date


class Kierunek(Enum):
    PRZYJETA = auto()
    DOKONANA = auto()


@dataclass(frozen=True, slots=True)
class DaneGotowki:
    kierunek: Kierunek
    # Kwota razem z powiązanymi operacjami.
    kwota: Decimal
    # Kurs średni NBP obowiązujący w dniu transakcji.
    kurs: Decimal
    za_towar: bool


@dataclass(frozen=True, slots=True)
class SprawdzGotowke:
    dzien: date
    kierunek: Kierunek
    kwota: Decimal
    # None znaczy, że kurs bierze się z tabeli NBP na dzień transakcji.
    kurs: Decimal | None
    za_towar: bool


@dataclass(frozen=True, slots=True)
class DanePkd:
    # JDG: dzień zmiany wpisu w CEIDG. Spółka: dzień wniosku o zmianę przedmiotu działalności.
    zmiana_wpisu: date | None


@dataclass(frozen=True, slots=True)
class SprawdzPkd:
    dzien: date
    zmiana_wpisu: date | None


class Pelnomocnictwo(Enum):
    DEKLARACJE_ELEKTRONICZNE = auto()
    OGOLNE_PODATKOWE = auto()
    INNE = auto()


class Adresat(Enum):
    URZAD_ALBO_SAD = auto()
    KSEF_LUB_KONTRAHENT = auto()


@dataclass(frozen=True, slots=True)
class DanePelnomocnictwa:
    rodzaj: Pelnomocnictwo
    adresat: Adresat
    bliska_osoba: bool
    ubezpieczenia: bool
    # Liczba par mocodawca i pełnomocnik w dokumencie.
    stosunki: int


@dataclass(frozen=True, slots=True)
class SprawdzPelnomocnictwo:
    dzien: date
    rodzaj: Pelnomocnictwo
    adresat: Adresat
    bliska_osoba: bool
    ubezpieczenia: bool
    stosunki: int
