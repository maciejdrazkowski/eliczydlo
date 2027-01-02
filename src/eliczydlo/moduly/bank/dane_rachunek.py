"""Typy rachunków: kartoteka firmy i kontrahentów, polecenia i wyniki usług rachunków."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum


class Wlasciciel(Enum):
    WLASNY = "wlasny"
    KONTRAHENT = "kontrahent"


class RodzajRachunku(Enum):
    ROZLICZENIOWY = "rozliczeniowy"
    VAT = "vat"
    INNY = "inny"


class ZrodloRachunku(Enum):
    RECZNIE = "recznie"
    WYCIAG = "wyciag"
    WYKAZ = "wykaz"
    FAKTURA = "faktura"


class StanKartoteki(Enum):
    CZYNNY = "czynny"
    WYCOFANY = "wycofany"


@dataclass(frozen=True, slots=True)
class PokazRachunki:
    czyje: Wlasciciel | None


@dataclass(frozen=True, slots=True)
class Rachunek:
    id: int
    czyj: Wlasciciel
    nazwa: str
    iban: str
    waluta: str | None
    rodzaj: RodzajRachunku | None
    domyslny: bool
    bank: str | None
    nip: str | None
    zrodlo: ZrodloRachunku
    zrodlo_dzien: date | None
    stan: StanKartoteki
    # Najnowsze sprawdzenie z N17-1-2; None = nie sprawdzono
    w_wykazie: bool | None
    sprawdzono: date | None


@dataclass(frozen=True, slots=True)
class ListaRachunkow:
    wiersze: tuple[Rachunek, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RachunekFirmy:
    id: int
    numer: str
    waluta: str
    nazwa: str
    rodzaj: RodzajRachunku
    od: date | None
    do: date | None


@dataclass(frozen=True, slots=True)
class DodajRachunek:
    nazwa: str
    iban: str
    bank: str | None
    waluta: str
    domyslny: bool
    rodzaj: RodzajRachunku


@dataclass(frozen=True, slots=True)
class ZmienRachunek:
    rachunek_id: int
    nazwa: str
    waluta: str


@dataclass(frozen=True, slots=True)
class WycofajRachunek:
    rachunek_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class UstawDomyslny:
    rachunek_id: int


@dataclass(frozen=True, slots=True)
class PrzywrocRachunek:
    rachunek_id: int


@dataclass(frozen=True, slots=True)
class PodgladRachunku:
    iban: str
    waluta: str
    domyslny: bool
    dotad_domyslny: str | None
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapisanyRachunek:
    id: int
    iban: str


@dataclass(frozen=True, slots=True)
class UstawRachunekZus:
    numer: str
    od: date
