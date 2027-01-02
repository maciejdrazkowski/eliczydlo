"""Dane rozliczeń w czasie: rodzaje rozliczeń, polecenia zapisu raty i rezerwy oraz dane, z którymi reguła liczy ratę."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajRozliczenia(Enum):
    KOSZT_PRZYSZLY = auto()
    PRZYCHOD_PRZYSZLY = auto()
    KOSZT_NIEPONIESIONY = auto()


@dataclass(frozen=True, slots=True)
class DaneRaty:
    """Kwota z dekretu źródłowego, liczba miesięcy rozliczenia, numer raty i próg z polityki na dzień dekretu."""

    kwota: Decimal
    miesiecy: int
    numer_raty: int
    prog: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszRate:
    """Rata rozliczenia. Pierwszy i ostatni miesiąc rozliczenia wskazują dwa okresy, a `miesiac` to miesiąc raty."""

    dekret_id: int
    rodzaj: RodzajRozliczenia
    okres_od: Okres
    okres_do: Okres
    miesiac: Okres
    konto_wynikowe: str
    osoba_odpowiedzialna: str


@dataclass(frozen=True, slots=True)
class ZapiszRezerweKosztu:
    numer: str
    kwota: Decimal
    miesiac: Okres
    konto_wynikowe: str
    osoba_odpowiedzialna: str
