"""Dane ścieżek po przeniesieniu: zamiana korzenia, brakujące pliki i ponowienie zapisu oczekujących."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ZamianaKorzenia:
    """Korzeń zapisany w bazie (`z`) i jego miejsce na tym komputerze (`na`). Pusty `z` to korzeń ścieżek względnych."""

    z: str
    na: Path


@dataclass(frozen=True, slots=True)
class PokazPliki:
    """Stan plików nie ma pól: sprawdza każdy wiersz `plik` firmy."""


@dataclass(frozen=True, slots=True)
class BrakujacyPlik:
    id: int
    nazwa: str
    sciezka: str


@dataclass(frozen=True, slots=True)
class StanPlikow:
    wiersze: tuple[BrakujacyPlik, ...]
    uwagi: tuple[str, ...]
    istnieje: int
    bez_sciezki: int


@dataclass(frozen=True, slots=True)
class PonowPliki:
    """Ponowienie nie ma pól: zapisuje wszystko, co czeka w `plik_oczekujacy`."""


@dataclass(frozen=True, slots=True)
class WynikPonowienia:
    """Nazwy dokumentów zapisanych i nieudanych. Nieudana pozycja ma nazwę i przyczynę."""

    zapisane: tuple[str, ...]
    nieudane: tuple[str, ...]
