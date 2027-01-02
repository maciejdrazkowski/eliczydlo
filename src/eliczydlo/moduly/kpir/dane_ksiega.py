"""Dane księgi KPiR: wiersze do listy i wydruku, sumy kolumn, miesiąc do zamknięcia i otwarcia. Bez SQL i reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum, auto

from eliczydlo.moduly.kpir.dane_wpis import KwotaWpisu, OznaczenieWpisu, RodzajDowodu, RodzajZapisu, ZrodloWpisu
from eliczydlo.silnik.okres import Okres


class SkladnikKwoty(StrEnum):
    PRZYCHOD = auto()
    KOSZT = auto()


class StronaZapisu(StrEnum):
    SPRZEDAZ = auto()
    ZAKUP = auto()


@dataclass(frozen=True, slots=True)
class WierszKsiegi:
    id: int
    lp: int
    data_ujecia: date
    numer_ksef: str | None
    numer_dowodu: str | None
    kontrahent_identyfikator: str | None
    kontrahent_nazwa: str | None
    kontrahent_adres: str | None
    opis: str
    kwoty: tuple[KwotaWpisu, ...]
    razem_przychod: Decimal
    razem_wydatki: Decimal
    w_tym_natura: Decimal | None
    opis_br: str | None
    uwagi: str | None
    rodzaj_zapisu: RodzajZapisu
    koryguje_id: int | None
    oznaczenie: OznaczenieWpisu | None
    rodzaj_dowodu: RodzajDowodu
    zrodlo: ZrodloWpisu
    zrodlo_id: int | None


@dataclass(frozen=True, slots=True)
class SumyKolumn:
    okres: Okres
    sprzedaz: Decimal
    pozostale_przychody: Decimal
    razem_przychod: Decimal
    zakup_towarow: Decimal
    koszty_uboczne: Decimal
    wynagrodzenia: Decimal
    pozostale_wydatki: Decimal
    razem_wydatki: Decimal
    badania_rozwoj: Decimal


@dataclass(frozen=True, slots=True)
class WierszListy:
    id: int
    lp: int
    data: date
    opis: str
    przychod: Decimal
    zakupy: Decimal
    wydatki: Decimal
    szczegoly: WierszKsiegi


@dataclass(frozen=True, slots=True)
class WynikKsiegi:
    wiersze: tuple[WierszListy, ...]
    uwagi: tuple[str, ...]
    suma_przychodu: Decimal
    suma_kosztow: Decimal


@dataclass(frozen=True, slots=True)
class PokazKsiege:
    # Dokładnie jedno z pól `miesiac` i `rok`. `narastajaco` dotyczy tylko miesiąca.
    miesiac: Okres | None
    rok: int | None
    narastajaco: bool = False
    skladnik: SkladnikKwoty | None = None


@dataclass(frozen=True, slots=True)
class ZamknijMiesiac:
    miesiac: Okres


@dataclass(frozen=True, slots=True)
class OtworzMiesiac:
    miesiac: Okres
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladMiesiaca:
    """Potwierdzenie zamknięcia albo otwarcia miesiąca: skutek, suma kontrolna i sumy kolumn."""

    skutki: tuple[str, ...]
    miesiac: str
    suma_kontrolna: str
    sprzedaz: Decimal
    pozostale_przychody: Decimal
    razem_przychod: Decimal
    zakup_towarow: Decimal
    koszty_uboczne: Decimal
    wynagrodzenia: Decimal
    pozostale_wydatki: Decimal
    razem_wydatki: Decimal
    badania_rozwoj: Decimal


@dataclass(frozen=True, slots=True)
class DokumentKsiegi:
    strona: StronaZapisu
    faktura_id: int | None
    numer: str
    kontrahent: str
    kwota: Decimal
    vat_nieodliczony: Decimal
    prywatny: bool
