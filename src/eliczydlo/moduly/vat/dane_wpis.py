"""Dane ewidencji VAT: rodzaje wpisów, nowy wpis i to, co usługa zwraca. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajWpisu(Enum):
    SPRZEDAZ = auto()
    ZAKUP = auto()
    RAPORT_KASY = auto()
    WEWNETRZNY = auto()
    WNT = auto()
    IMPORT_TOWAROW = auto()
    IMPORT_USLUG = auto()
    DOSTAWA_ART17 = auto()
    PRZEMIESZCZENIE = auto()
    KOREKTA_NALICZONEGO = auto()
    ZLE_DLUGI = auto()


class PrawoOdliczenia(Enum):
    PELNE = auto()
    CZESCIOWE = auto()
    BRAK = auto()


@dataclass(frozen=True, slots=True)
class KwotaPola:
    # Kod z `vat.pola_ewidencji` na ostatni dzień okresu.
    pole: str
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class NowyWpis:
    rodzaj: RodzajWpisu
    # Miesiąc ewidencji.
    okres: Okres
    dowod: str
    data_wystawienia: date
    data_sprzedazy: date | None
    data_obowiazku: date | None
    data_wplywu: date | None
    nr_ksef: str | None
    off: bool
    bfk: bool
    typ_dokumentu: str | None
    faktura_sprzedazy_id: int | None
    faktura_zakupu_id: int | None
    kraj: str | None
    nr_kontrahenta: str | None
    nazwa_kontrahenta: str | None
    waluta: str
    kwota_wal: Decimal | None
    kurs: Decimal | None
    tabela_nbp: str | None
    stawka: Decimal | None
    wartosc: Decimal | None
    ilosc: Decimal | None
    opis: str | None
    prawo_do_odliczenia: PrawoOdliczenia | None
    proporcja: Decimal | None
    # None: sprzedaż, przy której faktura tego nie mówi.
    srodek_trwaly: bool | None
    # Pełny podatek z dokumentu przed ograniczeniem odliczenia. None: nie zakup.
    podatek_dokumentu: Decimal | None
    udzial_pojazdu: Decimal | None
    kasowa: bool
    nabywca_czynny: bool | None
    tp: bool
    powod_braku_vat: str | None
    data_powrotu: date | None
    call_off_id: int | None
    wylaczenie_id: int | None
    kwoty: tuple[KwotaPola, ...]
    oznaczenia: tuple[str, ...]
    # Tylko wpis z wpłaty przy metodzie kasowej.
    zaplata_id: int | None = None


@dataclass(frozen=True, slots=True)
class KorektaNaliczonego:
    vat_wpis_id: int
    dzien: date
    kwota: Decimal
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanyWpis:
    id: int
    okres: Okres
    rodzaj: RodzajWpisu
    kwoty: tuple[KwotaPola, ...]
    # Id wpisu, który ten storno odwraca. None dla wpisu pierwotnego.
    storno_do: int | None


@dataclass(frozen=True, slots=True)
class EwidencjaOkresu:
    okres: Okres
    wiersze: tuple[ZapisanyWpis, ...]
    sumy: tuple[KwotaPola, ...]


@dataclass(frozen=True, slots=True)
class SprzedazWpisana:
    wpis_id: int
    dzien: date | None
    rodzaj: RodzajWpisu
    pole: str
    wartosc_netto: Decimal | None
    srodek_trwaly: bool | None


@dataclass(frozen=True, slots=True)
class WycofajWpis:
    wpis_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladWycofania:
    # Wszystko, co wpływa na skutek, idzie do skrótu potwierdzenia.
    skutki: tuple[str, ...]
    kontrahent: str
    dowod: str
    okres: str
    netto: Decimal | None
    vat: Decimal | None
