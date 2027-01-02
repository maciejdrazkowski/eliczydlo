"""Kształty podatków lokalnych: wpis za rok w gminie, raty, zapłaty i koniec obowiązku.

Wpis nie jest kasowany. Poprawa zmienia jego dokument, gminę i kwotę, a raty idą przez cofnięcie i nowe raty.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class PodatekLokalny(Enum):
    # Wartości są zapisem w kolumnie `podatek` i nie mogą się zmienić.
    NIERUCHOMOSCI = "nieruchomosci"
    SRODKI_TRANSPORTOWE = "srodki_transportowe"


class DokumentLokalny(Enum):
    DECYZJA = "decyzja"
    DEKLARACJA = "deklaracja"


@dataclass(frozen=True, slots=True)
class RataPodatku:
    termin: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszPodatekLokalny:
    podatek: PodatekLokalny
    rok: int
    dokument: DokumentLokalny
    gmina: str
    kwota: Decimal
    raty: tuple[RataPodatku, ...]


@dataclass(frozen=True, slots=True)
class PoprawPodatekLokalny:
    id: int
    dokument: DokumentLokalny
    gmina: str
    kwota: Decimal
    raty: tuple[RataPodatku, ...]


@dataclass(frozen=True, slots=True)
class WycofajPodatekLokalny:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZakonczPodatekLokalny:
    podatek: PodatekLokalny
    # `None` to wpis przeniesiony ze starego programu, bez gminy.
    gmina: str | None
    ostatni_dzien: date


@dataclass(frozen=True, slots=True)
class CofnijKoniecLokalnego:
    oswiadczenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZaplacRateLokalna:
    podatek_lokalny_id: int
    nr_raty: int
    data: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class CofnijZaplateLokalna:
    wplata_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WpisLokalny:
    """Czynny wiersz kartoteki tak jak czyta go baza."""

    id: int
    podatek: PodatekLokalny
    rok: int
    dokument: DokumentLokalny
    gmina: str | None
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WierszLokalny:
    id: int
    podatek: PodatekLokalny
    rok: int
    dokument: DokumentLokalny
    gmina: str | None
    kwota: Decimal
    zaplacono: Decimal


@dataclass(frozen=True, slots=True)
class PokazLokalne:
    rok: int


@dataclass(frozen=True, slots=True)
class ListaLokalnych:
    wiersze: tuple[WierszLokalny, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BrakLokalnego:
    podatek: PodatekLokalny
    gmina: str | None
    rok: int


@dataclass(frozen=True, slots=True)
class WynikLokalny:
    """Numer zapisu, który wynik operacji pokazuje i który cofnięcie bierze z listy."""

    id: int
    uwagi: tuple[str, ...] = ()
