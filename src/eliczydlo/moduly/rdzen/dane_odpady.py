"""Dane odpadów i BDO: wiersz ewidencji roku, polecenia operacji i wynik obowiązków."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class MasaOdpadu:
    kod: str
    niebezpieczny: bool
    komunalny: bool
    masa_kg: Decimal


@dataclass(frozen=True, slots=True)
class DaneBdo:
    odpady: tuple[MasaOdpadu, ...]
    transport_cudzych: bool
    # Pozwolenie zintegrowane albo na wytwarzanie odpadów.
    pozwolenie: bool


@dataclass(frozen=True, slots=True)
class DaneZakonczeniaBdo:
    ma_wpis: bool
    sklada_sprawozdanie: bool


@dataclass(frozen=True, slots=True)
class ZapiszOdpad:
    rok: int
    kod: str
    niebezpieczny: bool
    komunalny: bool
    masa_kg: Decimal


@dataclass(frozen=True, slots=True)
class WycofajOdpad:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class SprawdzBdo:
    rok: int
    transport_cudzych: bool
    pozwolenie: bool


@dataclass(frozen=True, slots=True)
class SprawdzZakonczenieBdo:
    dzien: date
    ma_wpis: bool
    sklada_sprawozdanie: bool


@dataclass(frozen=True, slots=True)
class ZapiszZlozenieBdo:
    rok: int
    dzien_zlozenia: date


@dataclass(frozen=True, slots=True)
class WynikBdo:
    rok: int
    wpis_wymagany: bool
    ewidencja_wytworcy: bool
    ewidencja_transportu: bool
    # None, gdy przepis nie daje ustalenia: bez ewidencji wytwórcy i bez transportu cudzych odpadów.
    uproszczona: bool | None
    sprawozdanie: Termin | None
    obliczenie: Obliczenie
