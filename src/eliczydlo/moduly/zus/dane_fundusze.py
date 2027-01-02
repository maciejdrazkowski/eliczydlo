"""Dane Funduszu Pracy i FS właściciela: wejścia reguły, polecenia zapisu podstawy i wynik zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class Plec(Enum):
    KOBIETA = "kobieta"
    MEZCZYZNA = "mezczyzna"


@dataclass(frozen=True, slots=True)
class DaneFunduszy:
    # Podstawa E i R z tego miesiąca, przed limitem roku (podstawa_er ze składek społecznych).
    podstawa_er: Decimal
    # E i R z innych tytułów w miesiącu; 0 znaczy, że ich nie ma.
    inne_podstawy: Decimal
    # Dni obowiązkowych E i R minus dni niezdolności z zasiłkiem.
    dni_podstawy: int
    miesiac: Okres
    er_obowiazkowe: bool
    zwolniony: bool
    # Brak płci albo daty urodzenia to rachunek bez osoby: wiek nie jest znany, a składka liczy się dalej.
    plec: Plec | None
    data_urodzenia: date | None


@dataclass(frozen=True, slots=True)
class FunduszeWlasciciela:
    osoba_id: int
    miesiac: Okres
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class ZapiszPodstaweFp:
    osoba_id: int
    miesiac: Okres
    podstawa: Decimal


@dataclass(frozen=True, slots=True)
class WynikPodstawyFp:
    # Numer i tabela są potrzebne do cofnięcia przez `rdzen.wpis_cofnij`.
    id: int
    tabela: TabelaWpisu


@dataclass(frozen=True, slots=True)
class PelnySkladkiRoku:
    spoleczne: Decimal
    fundusz_pracy: Decimal
    obliczenia: tuple[Obliczenie, ...]
