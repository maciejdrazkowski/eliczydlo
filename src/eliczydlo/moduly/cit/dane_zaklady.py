"""Dane informacji o zakładach CIT-ST, art. 28 ust. 1 ustawy o CIT: zakład, odpowiedź o gminie siedziby i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class Zaklad:
    gmina: str
    powiat: str
    wojewodztwo: str
    # Osoby zatrudnione na podstawie umowy o pracę według stanu na 31 grudnia.
    zatrudnieni: int


@dataclass(frozen=True, slots=True)
class DaneZaklady:
    rok_kalendarzowy: int
    gmina_siedziby: str
    zaklady: tuple[Zaklad, ...]


@dataclass(frozen=True, slots=True)
class ZapiszZaklady:
    rok_kalendarzowy: int
    gmina_siedziby: str
    zaklady: tuple[Zaklad, ...]


@dataclass(frozen=True, slots=True)
class OdpowiedziZaklady:
    gmina_siedziby: str


@dataclass(frozen=True, slots=True)
class PokazZaklady:
    rok_kalendarzowy: int


@dataclass(frozen=True, slots=True)
class ListaZakladow:
    wiersze: tuple[Zaklad, ...]


@dataclass(frozen=True, slots=True)
class OdnotujZaklady:
    rok_kalendarzowy: int
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapisaneZaklady:
    rok_kalendarzowy: int
    liczba: int


@dataclass(frozen=True, slots=True)
class WynikZlozeniaZaklady:
    id: int
    rok_kalendarzowy: int
