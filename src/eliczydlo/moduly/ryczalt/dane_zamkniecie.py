"""Dane zamknięcia ewidencji ryczałtu: polecenia miesiąca i roku, podgląd, wynik i wiersze sumy kontrolnej."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu
from eliczydlo.silnik.okres import Okres


def okres_tekst(okres: Okres) -> str:
    """Rok jako RRRR, miesiąc jako MM.RRRR, tak jak pokazują się w odmowach i w pytaniach."""
    if okres == Okres.rok(okres.od.year):
        return f"{okres.od.year}"
    return f"{okres.od:%m.%Y}"


@dataclass(frozen=True, slots=True)
class ZamknijMiesiac:
    miesiac: Okres


@dataclass(frozen=True, slots=True)
class OtworzMiesiac:
    miesiac: Okres
    powod: str


@dataclass(frozen=True, slots=True)
class ZamknijRok:
    rok: int


@dataclass(frozen=True, slots=True)
class OtworzRok:
    rok: int
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladZamkniecia:
    okres: Okres
    liczba_wpisow: int
    suma: Decimal
    suma_najmu: Decimal
    # Sumy części stawek wpisów działalności, np. „8,5 %: 1 000,00 zł; 3 %: 200,00 zł”.
    wedlug_stawek: str
    # Suma wpisów działalności, które nie mają części stawek, bo reguła ich nie policzyła.
    bez_stawki: Decimal
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikZamkniecia:
    id: int
    okres: Okres
    zdanie: str


@dataclass(frozen=True, slots=True)
class WierszSumy:
    # Pola wiersza ewidencji, z których liczy się suma kontrolna zamknięcia. Nabywcy tu nie ma, bo wolno go uzupełnić
    # po zamknięciu.
    id: int
    data_uzyskania: date
    numer_dowodu: str
    rodzaj_wpisu: RodzajWpisu
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapisZamkniecia:
    # Wpis dziennika zamknięcia: okres, suma kontrolna i wersja przepisów, na które liczono sumę.
    okres: Okres
    suma_kontrolna: str
    wersja_danych: str
