"""Dane wystąpienia wspólnika ze spółki cywilnej: wejścia reguły, polecenia operacji i wyniki podglądu oraz zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_osoby import UdzialWspolnika
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class DaneWystapienia:
    """Kwoty wejścia reguły. Wszystkie podaje użytkownik, program ich nie liczy."""

    srodki: Decimal
    nadwyzka: Decimal
    wyplaty: Decimal
    wydatki_niekosztowe: Decimal
    wydatki_na_udzial: Decimal


@dataclass(frozen=True, slots=True)
class Wystap:
    """Polecenie wystąpienia. `wspolnik_id` to okno wspólnika, które kończy się `ostatni_dzien`."""

    wspolnik_id: str
    ostatni_dzien: date
    dzien_otrzymania: date
    jedna_wyplata: bool
    srodki: Decimal
    nadwyzka: Decimal
    wyplaty: Decimal
    wydatki_niekosztowe: Decimal
    wydatki_na_udzial: Decimal
    # Pozostali wspólnicy z udziałami od dnia po `ostatni_dzien`. Pusta lista, gdy zostaje jeden wspólnik.
    pozostali: tuple[UdzialWspolnika, ...]


@dataclass(frozen=True, slots=True)
class WynikWystapienia:
    obliczenie: Obliczenie
    przychod: Decimal
    dochod: Decimal
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PodgladWystapienia:
    skutki: tuple[str, ...]
    osoba: str
    ostatni_dzien: date
    dzien_otrzymania: date
    przychod: Decimal
    dochod: Decimal
    pozostali: tuple[UdzialWspolnika, ...]


@dataclass(frozen=True, slots=True)
class CofnijWystapienie:
    wspolnik_id: str
    powod: str


@dataclass(frozen=True, slots=True)
class KwotyWystapienia:
    # Dzień otrzymania pieniędzy.
    dzien: date
    przychod: Decimal
    dochod: Decimal
