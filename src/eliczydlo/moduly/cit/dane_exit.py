"""Dane podatku od niezrealizowanych zysków: zdarzenie, składnik majątku, wejście liczenia, odpowiedzi dnia i wynik zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class ZdarzenieExit(Enum):
    PRZENIESIENIE_SKLADNIKA = "przeniesienie_skladnika"
    ZMIANA_REZYDENCJI = "zmiana_rezydencji"


# Nazwy członków są zapisywane w bazie małymi literami, więc wartości to te same słowa.
class CelCzasowy(Enum):
    BRAK = "brak"
    PLYNNOSC = "plynnosc"
    PRZEWLASZCZENIE = "przewlaszczenie"
    WYMOGI_KAPITALOWE = "wymogi_kapitalowe"


@dataclass(frozen=True, slots=True)
class SkladnikExit:
    nazwa: str
    wartosc_rynkowa: Decimal
    wartosc_podatkowa: Decimal
    zostaje_w_polskim_zakladzie: bool
    cel_czasowy: CelCzasowy
    # Liczba miesięcy przeniesienia. Wymagana, gdy cel nie jest BRAK, bo od niej zależy zwolnienie z art. 24g.
    miesiace_przeniesienia: int | None
    zwolniony_art_24h: bool


@dataclass(frozen=True, slots=True)
class DaneExit:
    zdarzenie: ZdarzenieExit
    # Dzień powstania dochodu: dzień przed utratą przypisania do Polski albo przed zmianą rezydencji.
    dzien: date
    skladniki: tuple[SkladnikExit, ...]
    podatek_zagraniczny: Decimal
    dochod_zagraniczny: Decimal
    # Likwidacja albo przejęcie spółki. `None`, gdy nie nastąpiło.
    dzien_ustania_bytu: date | None


# Odpowiedzi dnia trzymane w tabelach rdzenia: zdarzenie i dzień ustania bytu jako oświadczenia, kwoty zagraniczne jako kwoty.
@dataclass(frozen=True, slots=True)
class OdpowiedziExit:
    zdarzenie: ZdarzenieExit
    dzien_ustania_bytu: date | None
    podatek_zagraniczny: Decimal
    dochod_zagraniczny: Decimal


@dataclass(frozen=True, slots=True)
class CofnijExit:
    dzien: date
    powod: str


@dataclass(frozen=True, slots=True)
class PokazExit:
    dzien: date


@dataclass(frozen=True, slots=True)
class WynikExit:
    zdanie: str
