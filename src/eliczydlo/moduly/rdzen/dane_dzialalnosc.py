"""Dane zawieszenia działalności: polecenia, wyniki i typy, które czytają usługa, reguły i ekran."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class Zatrudnienie(Enum):
    BRAK = auto()
    TYLKO_NA_URLOPACH = auto()
    PRACUJACY = auto()


@dataclass(frozen=True, slots=True)
class DaneZawieszenia:
    """Wejście reguły zawieszenia. Dzień zawieszenia to `na_dzien` wywołania reguły."""

    zatrudnienie: Zatrudnienie
    # Pierwszy dzień działania po przerwie. `None` znaczy, że zawieszenie trwa bez terminu.
    dzien_wznowienia: date | None
    dzien_wniosku: date | None
    wszyscy_wspolnicy: bool | None


@dataclass(frozen=True, slots=True)
class Zawies:
    od: date
    zatrudnienie: Zatrudnienie
    dzien_wznowienia: date | None
    # Wniosek o zawieszenie, wymagany w spółce z o.o.
    dzien_wniosku: date | None
    # Odpowiedź wymagana tylko we wspólnej spółce cywilnej.
    wszyscy_wspolnicy: bool | None
    opieka: bool
    # `None` to brak odpowiedzi, nigdy „nie”.
    przychody_kasowo: bool | None


@dataclass(frozen=True, slots=True)
class PodgladZawieszenia:
    od: date
    ostatni_dzien: date | None
    skutki: tuple[str, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Wznow:
    """Wniosek o wznowienie działalności."""

    zawieszenie_id: int
    dzien_wznowienia: date
    dzien_wniosku: date | None


@dataclass(frozen=True, slots=True)
class ZapisaneZawieszenie:
    id: int
    od: date
    ostatni_dzien: date | None
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WierszZawieszenia:
    id: int
    od: date
    ostatni_dzien: date | None
    dzien_wniosku: date | None
    opieka: bool
    przychody_kasowo: bool | None


@dataclass(frozen=True, slots=True)
class PokazZawieszenia:
    """Polecenie listy zawieszeń. Bez pól: lista pokazuje wszystkie niewycofane okresy."""


@dataclass(frozen=True, slots=True)
class ListaZawieszen:
    wiersze: tuple[WierszZawieszenia, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WycofajZawieszenie:
    zawieszenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class OkresZawieszenia:
    """Wiersz `okres_zawieszenia` czytany z bazy. `None` w polach wniosku i odpowiedzi znaczy brak danych."""

    id: int
    rejestr: str
    podstawa: str
    od: date
    do: date | None
    zatrudnienie: Zatrudnienie | None
    dzien_wniosku: date | None
    dzien_wniosku_wznowienia: date | None
    wszyscy_wspolnicy: bool | None
    przychody_kasowo: bool | None
