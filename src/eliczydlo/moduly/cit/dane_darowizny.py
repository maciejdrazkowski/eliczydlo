"""Dane darowizn CIT: cele, darowizny przekazane i otrzymane, polecenia i wyniki usługi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class CelDarowizny(Enum):
    POZYTEK_PUBLICZNY = "pozytek_publiczny"
    KULT_RELIGIJNY = "kult_religijny"
    KSZTALCENIE_ZAWODOWE = "ksztalcenie_zawodowe"


class KierunekDarowizny(Enum):
    PRZEKAZANA = "przekazana"
    OTRZYMANA = "otrzymana"


class RodzajDarowizny(Enum):
    # Darowizna na kształcenie zawodowe: pieniądze albo materiały dydaktyczne lub środki trwałe (art. 18 ust. 1ca)
    GOTOWKA = "gotowka"
    RZECZ = "rzecz"


@dataclass(frozen=True, slots=True)
class Darowizna:
    cel: CelDarowizny
    kwota: Decimal
    udokumentowana: bool
    obdarowany_wykluczony: bool
    zaliczona_do_kosztow: bool
    # Pola pytają tylko przy kształceniu zawodowym. Przy innych celach reguła ich nie czyta.
    rodzaj: RodzajDarowizny | None
    # Rzecz kompletna, zdatna do użytku i nie starsza niż 12 lat (art. 18 ust. 1ca)
    rzecz_kompletna_do_12_lat: bool | None


@dataclass(frozen=True, slots=True)
class DaneDarowizn:
    darowizny: tuple[Darowizna, ...]
    dochod_laczny: Decimal


@dataclass(frozen=True, slots=True)
class DarowiznaOtrzymana:
    darczynca: str
    osoba_prawna: bool
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DaneDarowiznOtrzymanych:
    darowizny: tuple[DarowiznaOtrzymana, ...]
    dochod: Decimal


@dataclass(frozen=True, slots=True)
class DodajDarowizne:
    cel: CelDarowizny
    data: date
    kwota: Decimal
    obdarowany: str
    identyfikator: str
    adres: str
    udokumentowana: bool
    obdarowany_wykluczony: bool
    zaliczona_do_kosztow: bool
    rodzaj_darowizny: RodzajDarowizny | None
    rzecz_kompletna_do_12_lat: bool | None


@dataclass(frozen=True, slots=True)
class DodajDarowizneOtrzymana:
    data: date
    kwota: Decimal
    darczynca: str
    adres: str
    osoba_prawna: bool


@dataclass(frozen=True, slots=True)
class CofnijDarowizne:
    darowizna_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazDarowizny:
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapisanaDarowizna:
    id: int
    kierunek: KierunekDarowizny
    data: date
    kwota: Decimal
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WierszDarowizny:
    id: int
    kierunek: KierunekDarowizny
    data: date
    kwota: Decimal
    kontrahent: str
    cel: CelDarowizny | None


@dataclass(frozen=True, slots=True)
class ListaDarowizn:
    wiersze: tuple[WierszDarowizny, ...]
    uwagi: tuple[str, ...]
