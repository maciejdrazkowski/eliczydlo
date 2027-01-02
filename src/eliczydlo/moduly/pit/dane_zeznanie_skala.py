"""Dane podstawy zeznania na skali PIT-36: źródła dochodu po zwolnieniach, odliczenia, małżonek i kwoty z zagranicy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.pit.dane_rozliczenie_ulg import KwotaUlgi
from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny
from eliczydlo.moduly.pit.dane_zeznanie_liniowe import RozliczenieDlugow


class ZrodloSkali(Enum):
    PRACA = auto()
    EMERYTURA = auto()
    DZIALALNOSC = auto()
    OSOBISTA = auto()
    INNE = auto()


class Rozliczenie(Enum):
    # Kolejność jak w polu P_6 formularza PIT-36: 1, 2, 4 i 3.
    SAMODZIELNIE = auto()
    Z_MALZONKIEM = auto()
    SAMOTNY_RODZIC = auto()
    PO_SMIERCI_MALZONKA = auto()


@dataclass(frozen=True, slots=True)
class DochodZrodla:
    # Kwoty po zwolnieniach, jeden wpis na źródło. Strata jednego źródła nie zmniejsza dochodu innego.
    zrodlo: ZrodloSkali
    dochod: Decimal
    strata: Decimal


@dataclass(frozen=True, slots=True)
class OdliczeniaPodatnika:
    # Strata z lat ubiegłych odlicza się tylko od dochodu z działalności.
    strata_z_lat: Decimal
    # Składki na ubezpieczenia społeczne: z działalności i składki z PIT-11.
    spoleczne: Decimal
    # Odliczenia osobiste po limitach: IKZE, pozostałe i rehabilitacja.
    pozostale: Decimal
    ulga_br: Decimal
    ulgi_firmowe: tuple[KwotaUlgi, ...]
    doliczenia_ulg: Decimal
    # Zwroty kwot odliczonych i doliczenie IP Box, które idą do dochodu.
    doliczenie_dochodu: Decimal
    dlugi: RozliczenieDlugow | None


@dataclass(frozen=True, slots=True)
class MalzonekSkali:
    przychod: Decimal
    koszty: Decimal
    spoleczne: Decimal


@dataclass(frozen=True, slots=True)
class DanePodstawySkali:
    rozliczenie: Rozliczenie
    zrodla: tuple[DochodZrodla, ...]
    # Dochód wyłączony do IP Box, może być ujemny.
    ip_wylaczony: Decimal
    # Doliczenie po zwolnieniu łączy się także ze stratą.
    doliczenie_po_zwolnieniu: Decimal
    # Rok zwolnienia z zaliczek: dochodu z działalności nie łączy się z dochodami z innych źródeł.
    rok_bez_zaliczek: bool
    odliczenia: OdliczeniaPodatnika
    # Brak danych małżonka to None. Przy samodzielnym rozliczeniu i samotnym rodzicu musi być None.
    malzonek: MalzonekSkali | None
    kraje: tuple[PodatekZagraniczny, ...]
    dochod_zwolniony: Decimal
    zwrot_od_podatku: Decimal
