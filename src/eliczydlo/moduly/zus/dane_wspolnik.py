"""Dane okien i decyzji wspólnika: wycofanie, cofnięcie decyzji, odczyt okresów i składek wpisanych ręcznie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto
from typing import assert_never

from eliczydlo.moduly.zus.dane_kartoteka import TytulSkladek, WynikZapisu
from eliczydlo.silnik.okres import Okres


class TabelaOkna(Enum):
    OKRES = auto()
    ULGA = auto()
    OKRES_WSPOLNIKA = auto()
    ETAT = auto()


class DecyzjaWspolnika(Enum):
    CHOROBOWA = auto()
    TYTUL = auto()


@dataclass(frozen=True, slots=True)
class WycofajOkno:
    tabela: TabelaOkna
    wiersz_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class CofnijDecyzjeWspolnika:
    tabela: DecyzjaWspolnika
    wiersz_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazOkresyWspolnika:
    osoba_id: int


@dataclass(frozen=True, slots=True)
class WierszOkresuWspolnika:
    id: int
    rodzaj: str
    od: date
    do: date | None
    trwa: bool
    kod_tytulu: str | None
    tytul: TytulSkladek | None
    tytul_od: date | None
    chorobowa: bool | None


@dataclass(frozen=True, slots=True)
class ListaOkresowWspolnika:
    wiersze: tuple[WierszOkresuWspolnika, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SkladkiWspolnika:
    miesiac: Okres
    spoleczne: Decimal | None
    zdrowotna: Decimal | None


@dataclass(frozen=True, slots=True)
class WycofajZapisyOsoby:
    # Zapis w dzienniku niesie powód, bo cofnięte składki i okresy nie mają własnego powodu w swoich wierszach.
    osoba_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikTytulu:
    # Komunikat wyboru tytułu mówi, który tytuł i od którego miesiąca, więc wynik niesie oba.
    wynik: WynikZapisu
    tytul: TytulSkladek
    od: date


def nazwa_tytulu(tytul: TytulSkladek) -> str:
    match tytul:
        case TytulSkladek.JDG:
            return "działalności"
        case TytulSkladek.WSPOLNIK:
            return "wspólnika"
        case _:
            assert_never(tytul)
