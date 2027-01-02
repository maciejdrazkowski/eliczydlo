"""Dane deklaracji OSS i IOSS: sprzedaż okresu, kurs, korekty, wiersze i kwota do zapłaty w euro.

Kwoty deklaracji są w euro (art. 130c ust. 6 i art. 138g ust. 6 ustawy o VAT). Złote przelicza reguła kursem EBC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.faktury.dane_oss import SprzedazOss, WysylkaOss
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class KorektaOss:
    """Podatek okresu już złożonego: teraz liczony i zapisany przy złożeniu, oba w euro."""

    okres: Okres
    panstwo: str
    podatek_teraz: Decimal
    podatek_zlozony: Decimal


@dataclass(frozen=True, slots=True)
class DaneOss:
    procedura: Procedura
    okres: Okres
    # Sprzedaż grupowana po państwie, stawce i walucie; jedna pozycja na trójkę.
    sprzedaz: tuple[SprzedazOss, ...]
    # Kurs EBC z ostatniego dnia okresu, zł za euro. None, gdy nie wpisano; potrzebny tylko dla złotych.
    kurs: Decimal | None
    korekty: tuple[KorektaOss, ...]
    # Sprzedaż WSTO okresu z krajem wysyłki. Dla IOSS pusta, bo tam towar jest importowany, a nie wysyłany z państwa UE.
    wysylki: tuple[WysylkaOss, ...]


@dataclass(frozen=True, slots=True)
class WierszOss:
    panstwo: str
    stawka: Decimal
    podstawa_eur: Decimal
    podatek_eur: Decimal


@dataclass(frozen=True, slots=True)
class DeklaracjaOss:
    okres: Okres
    wiersze: tuple[WierszOss, ...]
    korekty: tuple[KorektaOss, ...]
    # Uwagi dla człowieka o okresach, których korekty program nie wyliczył, z datami i numerami faktur.
    uwagi: tuple[str, ...]
    do_zaplaty_eur: Decimal
    termin: date
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class PokazDaneOss:
    procedura: Procedura
    okres: Okres


@dataclass(frozen=True, slots=True)
class WpiszKursOss:
    okres: Okres
    dzien_kursu: date
    kurs: Decimal


@dataclass(frozen=True, slots=True)
class CofnijKursOss:
    kurs_id: int
    powod: str
