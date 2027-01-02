"""Dane obowiązku prowadzenia ksiąg: wejście usługi, wejście reguły."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class SprawdzObowiazekKsiag:
    """Pola, które podaje użytkownik. Przychody dotyczą JDG i spółki cywilnej, spółka z o.o. ich nie podaje."""

    rok_od: date
    przychody_ze_sprzedazy: Decimal | None
    przychody_podatkowe: Decimal | None
    chce_dobrowolnie: bool


@dataclass(frozen=True, slots=True)
class DaneObowiazku:
    """Wejście reguły. Kurs i jego dzień wpisuje usługa z rdzenia, reguła tylko sprawdza dzień."""

    rok_od: date
    przychody_ze_sprzedazy: Decimal | None
    przychody_podatkowe: Decimal | None
    kurs_euro: Decimal | None
    kurs_dzien: date | None
    chce_dobrowolnie: bool
