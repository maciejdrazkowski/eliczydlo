"""Statusy osób płatnika i stopa wypadkowa: kształty wejść i wyników."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class RodzajStatusu(Enum):
    # Wartości to nazwy z kolumny `osoba_status.rodzaj`, bez nich baza nie przyjmie zapisu.
    EMERYTURA_RENTA = "emerytura_renta"
    NIEPELNOSPRAWNOSC_TYTUL = "niepelnosprawnosc_tytul"
    NIEPELNOSPRAWNOSC_ORZECZENIE = "niepelnosprawnosc_orzeczenie"
    FEP = "fep"


@dataclass(frozen=True, slots=True)
class ZapiszStatus:
    osoba_id: int
    rodzaj: RodzajStatusu
    od: date
    do: date | None
    wartosc: str
    podstawa: str


@dataclass(frozen=True, slots=True)
class ZapiszNiepelnosprawnosc:
    osoba_id: int
    od: date
    do: date | None
    cyfra_tytulu: str
    stopien: str
    podstawa: str


@dataclass(frozen=True, slots=True)
class ZakonczStatus:
    osoba_id: int
    rodzaj: RodzajStatusu
    ostatni_dzien: date


@dataclass(frozen=True, slots=True)
class WycofajStatus:
    status_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikStatusu:
    id: int
    opis: str


@dataclass(frozen=True, slots=True)
class StatusOsoby:
    rodzaj: RodzajStatusu
    od: date
    do: date | None
    wartosc: str


@dataclass(frozen=True, slots=True)
class ZapiszLiczbeUbezpieczonych:
    rok_skladkowy: int
    liczba: int


@dataclass(frozen=True, slots=True)
class UstawStope:
    od: date
    do: date | None
    bez_konca: bool
    stopa: Decimal
    podstawa: str


@dataclass(frozen=True, slots=True)
class PoprawStope:
    id: int
    od: date
    do: date | None
    bez_konca: bool
    stopa: Decimal
    podstawa: str


@dataclass(frozen=True, slots=True)
class DaneWypadkowe:
    liczba_ubezpieczonych: int | None
    stopa_z_zus: Decimal | None
