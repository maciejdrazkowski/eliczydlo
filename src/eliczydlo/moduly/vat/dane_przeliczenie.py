"""Dane przeliczenia kwot z walut i momentu wewnątrzwspólnotowej dostawy: wejścia reguł, polecenie i wynik przeliczenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class ZrodloKursu(Enum):
    NBP = auto()
    EBC = auto()


class Przeznaczenie(Enum):
    PODSTAWA = auto()
    # Podatek wykazany na fakturze zaokrągla się do groszy według art. 106e ust. 11, podstawa takiego przepisu nie ma.
    PODATEK_FAKTURY = auto()


@dataclass(frozen=True, slots=True)
class DanePrzeliczenia:
    kwota: Decimal
    waluta: str
    zrodlo: ZrodloKursu
    # Kurs i jego dzień podaje użytkownik przy kursie EBC, więc `None` to brak. Reguła odmawia z polem, którego brakuje.
    kurs: Decimal | None
    dzien_kursu: date | None
    dzien_odniesienia: date
    # Tylko kurs EBC. Liczy go usługa, bo reguła nie zna kalendarza zamknięć systemu TARGET.
    ostatni_dzien_ebc: date | None
    przeznaczenie: Przeznaczenie


@dataclass(frozen=True, slots=True)
class DaneWdt:
    dostawa: date
    # Brak faktury to `None`, a wtedy obowiązek powstaje najpóźniej w terminie.
    faktura: date | None


@dataclass(frozen=True, slots=True)
class PrzeliczKwote:
    kwota: Decimal
    waluta: str
    zrodlo: ZrodloKursu
    dzien_odniesienia: date
    przeznaczenie: Przeznaczenie
    # Kurs EBC podaje użytkownik w złotych za jednostkę waluty, a dzień to dzień ostatniego kursu EBC.
    kurs_ebc: Decimal | None
    dzien_kursu_ebc: date | None


@dataclass(frozen=True, slots=True)
class Przeliczenie:
    kwota_zl: Decimal
    kurs: Decimal
    dzien_kursu: date
    # Tabela NBP. Przy kursie EBC brak tabeli, więc `None`.
    tabela: str | None
    obliczenie: Obliczenie
