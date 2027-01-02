"""Dane spisu z natury KPiR: rodzaje, pozycje, polecenia i wyniki. Bez SQL, reguł i odmów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum, auto

from eliczydlo.moduly.kpir.dane_wycena import RodzajSkladnika


class RodzajSpisu(StrEnum):
    POCZATEK_ROKU = auto()
    KONIEC_ROKU = auto()
    ROZPOCZECIE = auto()
    UTRATA_RYCZALTU = auto()
    ZMIANA_WSPOLNIKA = auto()
    ZMIANA_UDZIALOW = auto()
    LIKWIDACJA = auto()
    MIESIECZNY = auto()
    ZARZADZONY = auto()


@dataclass(frozen=True, slots=True)
class PozycjaSpisu:
    rodzaj: RodzajSkladnika
    nazwa: str
    jednostka_miary: str
    ilosc: Decimal
    cena_pierwotna: Decimal | None
    cena_biezaca: Decimal | None
    materialy_bezposrednie: Decimal | None
    kurs_sredni: Decimal | None
    gatunek: str | None
    grupa: str | None
    waga: Decimal | None
    wlasciciel: str | None
    stawka_vat: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapiszSpis:
    rodzaj: RodzajSpisu
    dzien: date
    # Dzień, w którym zrobiono wycenę. Od niego liczy się termin wyceny.
    zakonczono: date
    po_cenach_nabycia: bool
    pozycje: tuple[PozycjaSpisu, ...]
    spis_pusty: bool
    pomniejszenie_22p: Decimal
    pomniejszenie_niezaplacone: Decimal
    koryguje_id: int | None
    powod: str | None


@dataclass(frozen=True, slots=True)
class PrzejmijSpis:
    rok: int


@dataclass(frozen=True, slots=True)
class WycofajSpis:
    spis_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazSpisy:
    rok: int


@dataclass(frozen=True, slots=True)
class Spis:
    id: int
    dzien: date
    rodzaj: RodzajSpisu
    wartosc: Decimal


@dataclass(frozen=True, slots=True)
class WynikSpisu:
    spis: Spis
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikSpisow:
    wiersze: tuple[Spis, ...]


@dataclass(frozen=True, slots=True)
class PodgladSpisu:
    dzien: date
    rodzaj: RodzajSpisu
    liczba_pozycji: int
    wartosc: Decimal
    uwagi: tuple[str, ...]
    skutki: tuple[str, ...]
