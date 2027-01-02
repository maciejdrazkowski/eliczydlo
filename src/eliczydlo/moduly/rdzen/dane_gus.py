"""Dane pobierania z rejestru REGON: kształty poleceń i wyniku. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.silnik.porty import SrodowiskoRegon


@dataclass(frozen=True, slots=True)
class PobierzZRejestru:
    """NIP podmiotu do sprawdzenia w REGON. Samo pobranie niczego nie zapisuje."""

    nip: str


@dataclass(frozen=True, slots=True)
class DaneZRejestru:
    """Dane podmiotu z REGON. `uwagi` to zdania dla człowieka, np. o danych próbnych albo o zakończonej działalności."""

    nip: str
    srodowisko: SrodowiskoRegon
    nazwa: str | None
    adres: str | None
    regon: str | None
    zakonczona: date | None
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UstawZrodloGus:
    """Rejestr, z którego program pobiera dane kontrahentów. Wybór obowiązuje od dziś do odwołania."""

    srodowisko: SrodowiskoRegon
