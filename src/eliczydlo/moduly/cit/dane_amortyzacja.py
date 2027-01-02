"""Dane stawek amortyzacyjnych CIT: Wykaz, indywidualna stawka, wartości niematerialne i zmiana stawki, art. 16i do 16m."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class PrzyczynaWspolczynnika(Enum):
    BRAK = auto()
    POGORSZONE = auto()
    ZLE = auto()
    INTENSYWNE = auto()
    POSTEP = auto()
    OBNIZENIE = auto()


@dataclass(frozen=True, slots=True)
class DaneStawkiWykazu:
    kod_wiersza: str
    przyczyna: PrzyczynaWspolczynnika
    wspolczynnik: Decimal | None
    stawka_obnizona: Decimal | None


class RodzajSkladnika(Enum):
    MASZYNA_GRUPY_3_6_8 = auto()
    SRODEK_TRANSPORTU = auto()
    BUDYNEK_LUB_BUDOWLA = auto()
    BUDYNEK_TRZYLETNI = auto()
    BUDYNEK_STAWKA_2_5 = auto()


@dataclass(frozen=True, slots=True)
class DaneStawkiIndywidualnejCit:
    rodzaj: RodzajSkladnika
    pierwszy_raz_w_ewidencji: bool
    uzywany_miesiecy: int | None
    wartosc_poczatkowa: Decimal
    wydatki_na_ulepszenie: Decimal | None
    wprowadzono: date
    oddano_pierwszy_raz: date | None
    okres_miesiecy: int


class RodzajWnip(Enum):
    LICENCJA_I_PRAWA_AUTORSKIE = auto()
    LICENCJA_FILMOWA = auto()
    PRACE_ROZWOJOWE = auto()
    POZOSTALE = auto()


@dataclass(frozen=True, slots=True)
class DaneStawkiWnip:
    rodzaj: RodzajWnip
    okres_miesiecy: int
    okres_umowy_miesiecy: int | None


class RodzajZmianyStawki(Enum):
    PODWYZSZENIE = auto()
    OBNIZENIE = auto()
    REZYGNACJA = auto()


@dataclass(frozen=True, slots=True)
class DaneZmianyStawki:
    rodzaj: RodzajZmianyStawki
    przyczyna: PrzyczynaWspolczynnika
    od_miesiaca: Okres
    wprowadzono: date
    poczatek_roku: date
    dzien_okolicznosci: date | None
    dzien_zmiany: date
    termin_zeznania: date
    dzialalnosc_zwolniona: bool
