"""Dane zaliczenia wpłaty i formy zapłaty: podatki, długi, wpłaty, wyniki i polecenie formy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class PodatekWplaty(Enum):
    # Jeden słownik dla długu i wskazania na przelewie, żeby podatnik wskazywał ten sam podatek, który widzi na zaległości.
    VAT = auto()
    PIT = auto()
    PIT4 = auto()
    PIT8AR = auto()
    RYCZALT = auto()
    CIT = auto()
    CIT_RYCZALT = auto()
    PCC = auto()
    ZUS = auto()
    LOKALNY = auto()
    INNY = auto()
    # Art. 62 § 6 wyłącza wpłaty wskazane na te podatki z zaliczania na inne zaległości.
    VAT_IMPORT = auto()
    AKCYZA_IMPORT = auto()
    RYCZALT_ZAGRANICZNY = auto()


class KanalZaplaty(Enum):
    PRZELEW = auto()
    INSTRUMENT_E_URZAD = auto()
    INSTRUMENT_POZA_E_URZEDEM = auto()
    GOTOWKA = auto()


@dataclass(frozen=True, slots=True)
class DaneFormyZaplaty:
    kanal: KanalZaplaty
    mikroprzedsiebiorca: bool
    oplata_skarbowa: bool
    zwiazany_z_dzialalnoscia: bool


@dataclass(frozen=True, slots=True)
class PolecenieFormyZaplaty:
    # Operacja potrzebuje dnia, a `DaneFormyZaplaty` go nie niesie, więc polecenie składa się z tych samych pól i dnia.
    dzien: date
    kanal: KanalZaplaty
    mikroprzedsiebiorca: bool
    oplata_skarbowa: bool
    zwiazany_z_dzialalnoscia: bool


@dataclass(frozen=True, slots=True)
class Dlug:
    id: str
    podatek: PodatekWplaty
    # Termin płatności po przesunięciu na dzień roboczy.
    termin: date
    # Niezapłacona należność w dniu wpłaty.
    kwota: Decimal
    # Odsetki z N11-1-1 na dzień wpłaty, zero przed terminem.
    odsetki: Decimal


@dataclass(frozen=True, slots=True)
class DaneZaliczenia:
    wplata: Decimal
    dzien: date
    # Brak wskazania to `None`, wtedy wpłatę zalicza się według terminów.
    wskazany_podatek: PodatekWplaty | None
    koszty_upomnienia: Decimal
    dlugi: tuple[Dlug, ...]


@dataclass(frozen=True, slots=True)
class ZaliczonyDlug:
    id: str
    na_naleznosc: Decimal
    na_odsetki: Decimal


@dataclass(frozen=True, slots=True)
class WynikZaliczenia:
    obliczenie: Obliczenie
    dlugi: tuple[ZaliczonyDlug, ...]
    na_koszty: Decimal
    nadwyzka: Decimal


@dataclass(frozen=True, slots=True)
class WplataNaDlug:
    # Storno to wpis z ujemną kwotą, a usługa sumuje wpisy jednego dnia.
    dzien: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class StanDlugu:
    # Należność bez odsetek, która zostaje do zapłaty na dzień `na`.
    pozostalo: Decimal
    # Odsetki do zapłaty na dzień `na`.
    odsetki: Decimal
    zaplacono_odsetek: Decimal
    # Odcinki odsetek i zaliczenia wpłat w kolejności dni.
    obliczenia: tuple[Obliczenie, ...]
