"""Dane stawek amortyzacyjnych CIT: Wykaz, indywidualna stawka, wartości niematerialne i zmiana stawki, art. 16i do 16m."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.cit.dane_roznice import ZrodloPrzychodow
from eliczydlo.silnik.okres import Okno, Okres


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


class MetodaCit(Enum):
    LINIOWA = auto()
    DEGRESYWNA = auto()
    JEDNORAZOWA_NISKA_WARTOSC = auto()


class RytmCit(Enum):
    MIESIECZNY = auto()
    KWARTALNY = auto()
    ROCZNY = auto()


class DzielnikSezonu(Enum):
    MIESIACE_SEZONU = auto()
    DWANASCIE = auto()


class PodstawaSkladnika(Enum):
    SRODEK_TRWALY = auto()
    WNIP = auto()
    FIRMA_KUPIONA = auto()
    FIRMA_Z_LEASINGU = auto()
    FIRMA_PRZENIESIONA = auto()


@dataclass(frozen=True, slots=True)
class DaneOdpisuCit:
    """Składnik i rata odpisu podatkowego, art. 16a do 16k. Sumy odpisów i zawieszenia podaje wołający."""

    podstawa: PodstawaSkladnika
    wlasny_lub_uprawniony: bool
    kompletny: bool
    samochod_osobowy: bool
    metoda: MetodaCit
    wartosc_poczatkowa: Decimal
    wprowadzono: date
    oddano: date
    stawka: Decimal | None
    wspolczynnik: Decimal | None
    rytm: RytmCit
    rata: Okres
    suma_odpisow: Decimal
    suma_odpisow_na_poczatek_roku: Decimal
    poczatek_roku_podatkowego: date
    zakonczono: date | None
    zawieszenia: tuple[Okno, ...]
    sezon_od: int | None
    sezon_do: int | None
    dzielnik_sezonu: DzielnikSezonu | None
    czesc_sfinansowana: Decimal


@dataclass(frozen=True, slots=True)
class UjmijOdpis:
    """Odpis za ratę do ujęcia w ewidencji podatkowej. Kwoty `nkup` i `samochod_nkup` liczy wołający."""

    srodek_opis: str
    dzien: date
    zrodlo: ZrodloPrzychodow
    odpis: Decimal
    odpis_bilansowy: Decimal
    nkup: Decimal
    samochod_nkup: Decimal
    dekret_id: int | None


@dataclass(frozen=True, slots=True)
class UjetyOdpis:
    roznice: tuple[int, ...]
