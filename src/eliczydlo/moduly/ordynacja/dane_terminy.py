"""Dane listy terminów: stany, polecenia, wiersze i wyniki. Żadnych reguł, SQL ani zapisów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import Zobowiazanie


class StanTerminu(Enum):
    PO_TERMINIE = auto()
    PILNE = auto()
    CZEKA = auto()
    ZROBIONE = auto()


@dataclass(frozen=True, slots=True)
class PokazTerminy:
    okres: Okres
    # Dołącza obowiązki niewykonane sprzed okresu, bo zaległość nie znika po zmianie roku.
    zalegle: bool


@dataclass(frozen=True, slots=True)
class TerminNaLiscie:
    id: int
    nazwa: str
    dzien: date
    kwota: Decimal | None
    opis_kwoty: str
    stan: StanTerminu
    wykonano: date | None
    wskazanie: str
    powtorzone: bool
    oswiadczenie_id: int | None
    powod_braku_kwoty: OpisOdmowy | None
    zobowiazanie: Zobowiazanie

    # Panel listy bierze tekst z odmowy kwoty, a kolumna czyta pola po nazwie, więc tekst wystawia wiersz.
    @property
    def komunikat_kwoty(self) -> str:
        if self.powod_braku_kwoty is None:
            return ""
        return self.powod_braku_kwoty.komunikat

    @property
    def co_dalej_kwoty(self) -> str:
        if self.powod_braku_kwoty is None:
            return ""
        return self.powod_braku_kwoty.co_dalej


@dataclass(frozen=True, slots=True)
class NieSprawdzono:
    id: int
    modul: str
    okres: Okres
    powod: OpisOdmowy


@dataclass(frozen=True, slots=True)
class WynikTerminow:
    wiersze: tuple[TerminNaLiscie, ...]
    niesprawdzone: tuple[NieSprawdzono, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZalatwTermin:
    wskazanie: str
    wykonano: date


@dataclass(frozen=True, slots=True)
class CofnijTermin:
    wskazanie: str
    powod: str


@dataclass(frozen=True, slots=True)
class WynikOznaczenia:
    wskazanie: str
    zdanie: str
