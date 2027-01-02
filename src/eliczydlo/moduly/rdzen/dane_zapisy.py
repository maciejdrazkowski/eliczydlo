"""Kształty zapisów rdzenia: oświadczenia, kwoty wpisane, wpłaty i lista wpisów.

Wykaz rodzajów wpłat jest zamknięty. Rodzaj oświadczenia i kwoty wpisanej nie ma wykazu,
bo to dowolny napis `moduł.nazwa`, który rdzeń przechowuje bez sprawdzania.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, StrEnum

from eliczydlo.silnik.okres import Okres


class RodzajWplaty(StrEnum):
    PIT_ZALICZKA = "pit_zaliczka"
    PIT_ROCZNY = "pit_roczny"
    RYCZALT = "ryczalt"
    RYCZALT_ROCZNY = "ryczalt_roczny"
    VAT = "vat"
    PIT4 = "pit4"
    PIT8AR = "pit8ar"
    PPK = "ppk"
    PFRON = "pfron"
    ZFSS = "zfss"
    PIT_DANINA = "pit_danina"
    SRODOWISKO = "srodowisko"
    PIT_ZALICZKA_ODSETKI = "pit_zaliczka_odsetki"
    PIT_UTRATA = "pit_utrata"
    CIT_ZALICZKA = "cit_zaliczka"
    CIT_BUDYNKI = "cit_budynki"
    CIT_ROCZNY = "cit_roczny"
    CIT_MINIMALNY = "cit_minimalny"
    CIT_EXIT = "cit_exit"
    CIT_CFC = "cit_cfc"
    CIT_NIERUCHOMOSCIOWA = "cit_nieruchomosciowa"
    CIT_POZA_CELEM = "cit_poza_celem"
    CIT_PRZEJSCIE = "cit_przejscie"
    CIT_PRZEKSZTALCENIE = "cit_przeksztalcenie"
    CIT_WYPLATY_WSPOLNIKOW = "cit_wyplaty_wspolnikow"
    CIT_ESTONSKI_PODZIAL = "cit_estonski_podzial"
    CIT_ESTONSKI_MIESIECZNY = "cit_estonski_miesieczny"
    CIT_ESTONSKI_ZMIANA_WARTOSCI = "cit_estonski_zmiana_wartosci"
    CIT_ESTONSKI_NIEUJAWNIONE = "cit_estonski_nieujawnione"
    CIT_ESTONSKI_ZYSK_NETTO = "cit_estonski_zysk_netto"
    CIT_ESTONSKI_ROZDYSPONOWANIE = "cit_estonski_rozdysponowanie"
    CIT_ZRODLO = "cit_zrodlo"
    ZUS_SPOLECZNE = "zus_spoleczne"
    ZUS_ZDROWOTNA = "zus_zdrowotna"
    ZUS_FP_FS = "zus_fp_fs"
    ZUS_PLATNIKA = "zus_platnika"
    ZUS_BEZ_PODZIALU = "zus_bez_podzialu"


RODZAJE_WPLAT: tuple[str, ...] = tuple(rodzaj.value for rodzaj in RodzajWplaty)


class RodzajZapisu(Enum):
    # Wartości są zapisem w kolumnie `rodzaj_zapisu` i nie mogą się zmienić.
    PIERWOTNY = "pierwotny"
    STORNO = "storno"
    POPRAWKA = "poprawka"


class TabelaWpisu(Enum):
    # Wartość to nazwa tabeli, bo cofnięcie wybiera funkcję po tabeli.
    OSWIADCZENIE = "oswiadczenie"
    KWOTA_WPISANA = "kwota_wpisana"
    WPLATA = "wplata"


@dataclass(frozen=True, slots=True)
class Oswiadczenie:
    id: int
    rodzaj: str
    kod: str
    od: date
    do: date | None
    osoba_id: int | None
    wartosc: str
    data_oswiadczenia: date | None


@dataclass(frozen=True, slots=True)
class KwotaWpisana:
    id: int
    kod: str
    okres: Okres
    osoba_id: int | None
    kwota: Decimal
    zrodlo: str | None


@dataclass(frozen=True, slots=True)
class NowaWplata:
    rodzaj: str
    data: date
    okres: str
    kwota: Decimal
    zwrot: bool = False
    uwagi: str | None = None
    dokument_id: int | None = None
    osoba_id: int | None = None


@dataclass(frozen=True, slots=True)
class Wplata:
    id: int
    rodzaj: str
    data: date
    okres: str
    kwota: Decimal
    uwagi: str | None
    dokument_id: int | None
    osoba_id: int | None
    rodzaj_zapisu: RodzajZapisu
    koryguje_id: int | None


@dataclass(frozen=True, slots=True)
class PokazWpisy:
    tabela: TabelaWpisu
    okres: Okres


@dataclass(frozen=True, slots=True)
class Wpis:
    id: int
    rodzaj: str
    kod: str
    od: date
    do: date | None
    osoba_id: int | None
    wartosc: str
    # Tabela, z której wiersz pochodzi; czynność „Cofnij wpis” przekazuje ją do `CofnijWpis`
    tabela: TabelaWpisu


@dataclass(frozen=True, slots=True)
class ListaWpisow:
    wiersze: tuple[Wpis, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CofnijWpis:
    tabela: TabelaWpisu
    wpis_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class CofnietyWpis:
    id: int


@dataclass(frozen=True, slots=True)
class PodgladCofniecia:
    skutki: tuple[str, ...]
    rodzaj: str
    okres: str
    wartosc: str


@dataclass(frozen=True, slots=True)
class Ustawienie:
    klucz: str
    wartosc: str
    od: date
    do: date | None
