"""Dane kontroli i postępowań podatkowych: rodzaje, wpis, polecenia i wyniki. Żadnych reguł ani SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from eliczydlo.silnik.okres import Okres


class RodzajPostepowania(Enum):
    # Wartość to zapis w bazie, zgodny z ograniczeniem CHECK w migracji.
    KONTROLA = "kontrola"
    POSTEPOWANIE = "postepowanie"
    # Art. 119g Ordynacji: postępowanie o unikanie opodatkowania, jedyny rodzaj z zawiadomieniem o doręczeniu.
    UNIKANIE = "unikanie"


class PodatekPostepowania(Enum):
    VAT = "VAT"
    # PIT obejmuje też ryczałt od przychodów ewidencjonowanych.
    PIT = "PIT"
    CIT = "CIT"


@dataclass(frozen=True, slots=True)
class Postepowanie:
    id: int
    rodzaj: RodzajPostepowania
    organ: str
    podatek: PodatekPostepowania
    okres: Okres
    wszczeto: date
    zakonczono: date | None
    decyzja: bool | None
    doreczono_zawiadomienie: date | None


@dataclass(frozen=True, slots=True)
class DodajPostepowanie:
    rodzaj: RodzajPostepowania
    organ: str
    podatek: PodatekPostepowania
    od_miesiaca: Okres
    do_miesiaca: Okres
    wszczeto: date


@dataclass(frozen=True, slots=True)
class ZakonczPostepowanie:
    postepowanie_id: int
    zakonczono: date
    decyzja: bool | None


@dataclass(frozen=True, slots=True)
class WznowPostepowanie:
    postepowanie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszDoreczenie:
    postepowanie_id: int
    doreczono: date


@dataclass(frozen=True, slots=True)
class WycofajPostepowanie:
    postepowanie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazPostepowania:
    """Lista nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class ListaPostepowan:
    wiersze: tuple[Postepowanie, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikPostepowania:
    # Numer potrzebny do cofnięcia: operacja czyta pole `id` z wyniku.
    id: int
    postepowanie: Postepowanie
    zdanie: str


@dataclass(frozen=True, slots=True)
class PodgladDodania:
    rodzaj: RodzajPostepowania
    podatek: PodatekPostepowania
    okres: Okres
    skutki: tuple[str, ...]
