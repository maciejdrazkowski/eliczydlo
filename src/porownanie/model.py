"""Typy porównania silników: obserwacje, przypadki, zdarzenia, pytania i różnice.

Typy są niezmienne, bo obserwacja raz odczytana nie może zmienić się w trakcie
porównania. Listy są krotkami z tego samego powodu.
"""

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from pathlib import Path


class Rodzaj(Enum):
    KWOTA = auto()
    LICZBA = auto()
    DATA = auto()
    TEKST = auto()
    WYNIK = auto()
    ODMOWA = auto()
    BRAK_POLA = auto()
    BRAK_FUNKCJI = auto()


class Chwila(Enum):
    PRZY_PRZELACZENIU = auto()
    NA_KONCU = auto()


@dataclass(frozen=True, slots=True)
class Obserwacja:
    pole: str
    rodzaj: Rodzaj
    wartosc: str


@dataclass(frozen=True, slots=True)
class Przypadek:
    id: str
    modul: str
    na_dzien: date
    cechy: tuple[str, str, str, str]
    dane: tuple[tuple[str, str], ...]
    brak: tuple[str, ...]
    pola: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Zdarzenie:
    nr: int
    modul: str
    dzien: date
    operacja: str
    dane: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Pytanie:
    nr: int
    modul: str
    na_dzien: date
    chwila: Chwila
    co: str
    dane: tuple[tuple[str, str], ...]
    pola: tuple[str, ...]
    zalezy_od: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Roznica:
    przypadek: str
    pole: str
    stary: Obserwacja
    nowy: Obserwacja


@dataclass(frozen=True, slots=True)
class Odpowiedz:
    """Odpowiedź jednej strony na pytanie firmy. `przypadek` ma postać `firma:<id>/<modul>/<nr>`.

    Plik `stary.json` albo `nowy.json` to krotka takich wpisów, a `porownaj` dobiera pary po `przypadek`.
    """

    przypadek: str
    pola: tuple[str, ...]
    obserwacje: tuple[Obserwacja, ...]


@dataclass(frozen=True, slots=True)
class Srodowisko:
    katalog: Path
    baza: Path
    config: Path
    dzien: date
