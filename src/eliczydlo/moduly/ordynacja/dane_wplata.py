"""Dane wpłaty na mikrorachunek podatkowy: podatek, okres, identyfikator i wynik dla urzędu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik


class TypIdentyfikatora(Enum):
    NIP = auto()
    PESEL = auto()


class TytulWplaty(Enum):
    PIT_ZALICZKA_SKALA = auto()
    PIT_ZALICZKA_LINIOWY = auto()
    PIT_36 = auto()
    PIT_36L = auto()
    DANINA = auto()
    CIT_ZALICZKA = auto()
    CIT_8 = auto()
    RYCZALT = auto()
    PIT_28 = auto()
    JPK_V7M = auto()
    JPK_V7K = auto()


class RodzajOkresu(Enum):
    ROK = auto()
    KWARTAL = auto()
    MIESIAC = auto()


@dataclass(frozen=True, slots=True)
class DaneWplaty:
    tytul: TytulWplaty
    okres: Okres
    # Dzień zapłaty, od którego zależy termin i rok obowiązywania przepisu.
    zaplata: date
    osoba_fizyczna: bool
    # Zarejestrowany w VAT na dzień zapłaty, czynny albo zwolniony.
    podatnik_vat: bool
    # Działalność z Prawa przedsiębiorców i kasa rejestrująca.
    nierejestrowana_z_kasa: bool
    nip: str | None
    pesel: str | None


@dataclass(frozen=True, slots=True)
class DaneWplatyZSymbolem:
    # Symbol formularza podaje płatnik (PIT-4R, PIT-8AR), więc nie ma go w `TytulWplaty`.
    symbol: str
    okres: Okres
    zaplata: date
    osoba_fizyczna: bool
    podatnik_vat: bool
    nierejestrowana_z_kasa: bool
    nip: str | None
    pesel: str | None


@dataclass(frozen=True, slots=True)
class WplataDoUrzedu:
    numer: str
    symbol: str
    okres: str
    # Litera pola 09 formularza: „N” dla NIP, „P” dla numeru PESEL.
    typ_identyfikatora: str
    identyfikator: str
    tytul: str


@dataclass(frozen=True, slots=True)
class PokazWplate:
    tytul: TytulWplaty
    okres: Okres
    zaplata: date
    kwota: Decimal
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class KartaWplaty:
    wplata: WplataDoUrzedu
    kwota: Decimal
    # Kod QR powstaje tylko dla kwoty od zera do 9999,99 zł. Zero nie ma sensu w przelewie, a większa kwota nie mieści się w formacie.
    tekst_qr: str | None
    obraz_qr: Plik | None


@dataclass(frozen=True, slots=True)
class ZapiszWspolnikVat:
    wspolnik_id: str
    od: date
    tak: bool
