"""Dane sankcji z art. 17 ryczałtu: wejście reguły, polecenia odczytu i zapisu decyzji oraz ich wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt


@dataclass(frozen=True, slots=True)
class DaneSankcji:
    # Dzień uzyskania przychodu, według którego liczy się przepisy.
    dzien: date
    # Kwota, którą organ określi albo którą podaje się do sprawdzenia, w złotych.
    przychod: Decimal
    # Stawka, która byłaby zastosowana przy ewidencjonowaniu. Przy sprzedaży rolnej reguła jej nie czyta.
    stawka: Decimal
    # Sprzedaż produktów rolnych z art. 6 ust. 1d ma stawkę z punktu 8 i nie ma granicy 75 %.
    sprzedaz_rolna: bool


@dataclass(frozen=True, slots=True)
class PokazSankcje:
    dzien: date
    przychod: Decimal
    punkt: Punkt
    sprzedaz_rolna: bool
    # Wspólnik spółki cywilnej, którego część przychodu to podgląd. Bez niego podgląd dotyczy firmy.
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class WynikSankcji:
    podstawa: Decimal
    ryczalt: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszDecyzje:
    rok: int
    wspolnik_id: str | None
    przychod: Decimal
    ryczalt: Decimal


@dataclass(frozen=True, slots=True)
class WynikDecyzji:
    zdanie: str
