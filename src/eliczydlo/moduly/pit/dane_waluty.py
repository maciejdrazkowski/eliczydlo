"""Dane przeliczenia waluty i różnicy kursowej PIT: kwota, kurs z dokumentu albo tabeli NBP i rodzaj zdarzenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajPrzeliczenia(Enum):
    PRZYCHOD = auto()
    KOSZT = auto()
    # Kwoty uprawniające do odliczenia, wydatki i podatek przelicza się kursem z dnia wydatku albo zapłaty podatku.
    ODLICZENIE_LUB_WYDATEK = auto()


@dataclass(frozen=True, slots=True)
class DanePrzeliczenia:
    rodzaj: RodzajPrzeliczenia
    # Część kwoty objęta jedną zapłatą. Korektę wywołujący podaje jako dodatnią i sam odwraca znak wyniku.
    kwota_wal: Decimal
    # Kod waluty z dokumentu. Kwota w złotych nie ma kursu, więc reguła ją odrzuca.
    waluta: str
    # Cena jednej jednostki waluty, nie tabela za 100 jednostek.
    kurs: Decimal
    data_kursu: date


class RodzajRoznicy(Enum):
    PRZYCHOD = auto()
    KOSZT = auto()
    SRODKI_WLASNE = auto()
    KREDYT_UDZIELONY = auto()
    KREDYT_OTRZYMANY = auto()


class ZrodloKursu(Enum):
    # Kurs, po którym bank rozliczył wpływ albo zapłatę.
    FAKTYCZNY = auto()
    # Kurs średni NBP z dnia roboczego przed zdarzeniem.
    SREDNI_NBP = auto()


@dataclass(frozen=True, slots=True)
class KursRoznicy:
    kurs: Decimal
    data_kursu: date
    zrodlo: ZrodloKursu
    # Numer tabeli NBP, z której pochodzi kurs średni. Kurs faktyczny go nie ma.
    tabela: str | None


@dataclass(frozen=True, slots=True)
class DaneRoznicyKursowej:
    rodzaj: RodzajRoznicy
    waluta: str
    kwota_wal: Decimal
    kurs_poczatkowy: KursRoznicy
    kurs_zaplaty: KursRoznicy
    # Średni kurs NBP z dnia zapłaty do sprawdzenia kursu faktycznego. Brak go znaczy, że kurs średni nie był pobrany.
    sredni_nbp_zaplaty: Decimal | None
