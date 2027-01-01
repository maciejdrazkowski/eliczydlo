"""Kontekst usługi: wszystko, czego usługa potrzebuje od wejścia, poza jej własnymi danymi.

Połączenie, zegar, przepisy i firma przychodzą z zewnątrz. Usługa ich nie tworzy.
Źródła zobowiązań, terminów i spraw to funkcje modułów z jawnego spisu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path

from eliczydlo.silnik.firma import Firma
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia, Sprawa, Zobowiazanie


class Wejscie(Enum):
    CLI = "CLI"
    STRONA = "STRONA"
    ZDALNE = "ZDALNE"
    WORKER = "WORKER"


@dataclass(frozen=True, slots=True)
class Wykonawca:
    osoba: str
    wejscie: Wejscie


@dataclass(frozen=True, slots=True)
class ZrodloZobowiazan:
    modul: str
    zobowiazania: Callable[[Kontekst, Okres], tuple[Zobowiazanie, ...]]


@dataclass(frozen=True, slots=True)
class ZrodloTerminow:
    modul: str
    termin_platnosci: Callable[[Kontekst, PodatekPrzedawnienia, Okres], date | None]


@dataclass(frozen=True, slots=True)
class ZrodloSpraw:
    modul: str
    sprawy: Callable[[Kontekst], tuple[Sprawa, ...]]


@dataclass(frozen=True, slots=True)
class Kontekst:
    conn: sqlite3.Connection
    zegar: Zegar
    przepisy: Przepisy
    firma: Firma
    wykonawca: Wykonawca
    porty: Porty
    config: Path
    katalog_plikow: Path
    zrodla_zobowiazan: tuple[ZrodloZobowiazan, ...]
    zrodla_terminow: tuple[ZrodloTerminow, ...]
    zrodla_spraw: tuple[ZrodloSpraw, ...]
    id_polecenia: str | None
    potwierdzony_podglad: str | None = None


@dataclass(frozen=True, slots=True)
class KontekstProgramu:
    """Kontekst bez bazy, dla poleceń, które nie otwierają firmy."""

    katalog_danych: Path
    config: Path | None
    zegar: Zegar
    przepisy: Przepisy
    wykonawca: Wykonawca
    id_polecenia: str | None
    potwierdzony_podglad: str | None = None
