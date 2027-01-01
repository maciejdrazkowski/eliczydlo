"""Dane należności: wejścia reguł odsetek ustawowych, stałych i kosztów egzekucji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class DaneOdsetekUstawowych:
    """Odcinki długu, w których należność była niezapłacona."""

    odcinki: tuple[OdcinekDlugu, ...]


@dataclass(frozen=True, slots=True)
class DaneOdsetekStalych:
    """Stopa roczna jako ułamek: 0.10 to 10 %."""

    kwota: Decimal
    stopa: Decimal
    okres: Okres


@dataclass(frozen=True, slots=True)
class DaneEgzekucji:
    """Kwoty jednego tytułu wykonawczego. `dzien` to dzień wyegzekwowania albo zapłaty."""

    naleznosc: Decimal
    odsetki: Decimal
    upomnienie: Decimal
    dobrowolnie: bool
    dzien: date
