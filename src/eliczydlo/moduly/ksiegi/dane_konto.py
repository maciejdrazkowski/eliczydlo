"""Plan kont: rodzaje i strony kont, konto w planie, polecenia i lista kont."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class RodzajKonta(Enum):
    BILANSOWE = auto()
    WYNIKOWE = auto()
    POZABILANSOWE = auto()


class TypSalda(Enum):
    WN = auto()
    MA = auto()
    DWUSTRONNE = auto()


@dataclass(frozen=True, slots=True)
class KontoPlanu:
    id: int
    numer: str
    nazwa: str
    rodzaj: RodzajKonta
    typ_salda: TypSalda
    w_dniu: bool
    wycofane: bool


@dataclass(frozen=True, slots=True)
class DodajKonto:
    """Analityka nie podaje rodzaju, strony salda ani `w_dniu`, bo dziedziczy je od syntetyki."""

    numer: str
    nazwa: str
    rodzaj: RodzajKonta | None
    typ_salda: TypSalda | None
    w_dniu: bool | None


@dataclass(frozen=True, slots=True)
class ZmienKonto:
    konto_id: int
    nazwa: str
    w_dniu: bool


@dataclass(frozen=True, slots=True)
class PokazKonta:
    dzien: date


@dataclass(frozen=True, slots=True)
class WczytajPlanWzorcowy:
    """Wczytanie nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class ListaKont:
    wiersze: tuple[KontoPlanu, ...]
