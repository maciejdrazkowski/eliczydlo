"""Dane zmiany profilu VAT, podatku i księgi: polecenia, podglądy, skutki wsteczne i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji, TrybZaliczekPit
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class ZmienVat:
    od: date
    status: StatusRejestracji
    czestotliwosc: Czestotliwosc | None
    metoda_kasowa: bool | None
    podstawa: str


@dataclass(frozen=True, slots=True)
class ZmienPit:
    od: date
    forma: Opodatkowanie
    zaliczki: TrybZaliczekPit | None


@dataclass(frozen=True, slots=True)
class ZmienKsiege:
    od: date
    ksiega: Ksiega


@dataclass(frozen=True, slots=True)
class ZmienPodatek:
    od: date
    forma: Opodatkowanie | None
    ksiega: Ksiega
    zaliczki: TrybZaliczekPit | None


class ZakresZmiany(Enum):
    VAT = auto()
    PODATEK = auto()


@dataclass(frozen=True, slots=True)
class ZlozonyMiesiac:
    okres: Okres
    rodzaj: str


@dataclass(frozen=True, slots=True)
class SkutekWstecz:
    zdanie: str
    zlozone: tuple[ZlozonyMiesiac, ...]


@dataclass(frozen=True, slots=True)
class PodgladProfilu:
    od: date
    bylo: str
    bedzie: str
    skutek: SkutekWstecz | None
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikProfilu:
    id: int
    od: date
    skutek: SkutekWstecz | None
