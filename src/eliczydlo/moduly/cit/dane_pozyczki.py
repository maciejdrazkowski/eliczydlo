"""Dane pożyczek ze wspólnikiem: kierunek, polecenia, wyniki i wiersze rejestru."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class KierunekPozyczki(Enum):
    # Wartość jest zapisana w kolumnie `kierunek`, więc zmiana nazwy członka nie zmienia danych w bazie.
    OD_WSPOLNIKA = "od_wspolnika"
    DLA_WSPOLNIKA = "dla_wspolnika"


@dataclass(frozen=True, slots=True)
class DodajPozyczke:
    kierunek: KierunekPozyczki
    wspolnik_nazwa: str
    data: date
    kwota: Decimal
    oprocentowana: bool


@dataclass(frozen=True, slots=True)
class WycofajPozyczke:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PozyczkaWspolnika:
    id: int
    kierunek: KierunekPozyczki
    wspolnik_nazwa: str
    data: date
    kwota: Decimal
    # None to pożyczka przeniesiona ze starego programu, który tej cechy nie zapisywał, więc nie wiadomo.
    oprocentowana: bool | None


@dataclass(frozen=True, slots=True)
class WynikPozyczki:
    pozyczka: PozyczkaWspolnika
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PokazPozyczki:
    na_dzien: date


@dataclass(frozen=True, slots=True)
class ListaPozyczek:
    wiersze: tuple[PozyczkaWspolnika, ...]
    uwagi: tuple[str, ...]
    razem_od: Decimal
    razem_dla: Decimal


@dataclass(frozen=True, slots=True)
class PodgladWycofaniaPozyczki:
    skutki: tuple[str, ...]
    wspolnik_nazwa: str
    data: date
    kwota: Decimal
