"""Dane diet podróży, terminu rozliczenia i kilometrówki pracownika.

Czas podróży podaje się jako wyjazd i powrót z godzinami. Dieta liczy się w czasie miejscowym, bez zmiany
czasu letniego. Kilometrówka zapisuje się raz na osobę, miesiąc i rodzaj pojazdu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class Posilki:
    # Posiłki, które pracodawca zapewnił. Liczba nie może być ujemna, a całodzienne wyżywienie zeruje dietę.
    sniadania: int
    obiady: int
    kolacje: int
    calodzienne: bool


@dataclass(frozen=True, slots=True)
class DanePodrozyKrajowej:
    wyjazd: datetime
    powrot: datetime
    posilki: Posilki


@dataclass(frozen=True, slots=True)
class DanePodrozyZagranicznej:
    # Od i do przekroczenia granicy, według § 12 rozporządzenia.
    wyjazd: datetime
    powrot: datetime
    posilki: Posilki


@dataclass(frozen=True, slots=True)
class PoliczDieteZagraniczna:
    podroz: DanePodrozyZagranicznej
    stawka: Decimal
    waluta: str


@dataclass(frozen=True, slots=True)
class WynikDietyZagranicznej:
    obliczenie: Obliczenie
    kwota: Decimal
    waluta: str


@dataclass(frozen=True, slots=True)
class DaneTerminuRozliczenia:
    """Termin liczy się od dnia zakończenia podróży, który podaje wołający, więc dane nie mają pól."""


class RodzajPojazduPracownika(Enum):
    SAMOCHOD_DO_900 = auto()
    SAMOCHOD_PONAD_900 = auto()
    MOTOCYKL = auto()
    MOTOROWER = auto()


@dataclass(frozen=True, slots=True)
class DaneKilometrowkiPracownika:
    rodzaj: RodzajPojazduPracownika
    kilometry: Decimal
    # Pusta stawka znaczy, że firma nie ustaliła niższej stawki, więc liczy się najwyższą z rozporządzenia.
    stawka_umowna: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapiszKilometrowke:
    osoba_id: int
    miesiac: Okres
    dzien_wyplaty: date
    dane: DaneKilometrowkiPracownika
    ewidencja_jest: bool
    pola_ust_7: bool
    potwierdzono: date | None


@dataclass(frozen=True, slots=True)
class WynikKilometrowki:
    obliczenie_id: int
    zwrot: Decimal
    wpis_id: int | None
    uwaga: str | None


@dataclass(frozen=True, slots=True)
class CofnijKilometrowke:
    obliczenie_id: int
    powod: str


# Polecenia formularzy są płaskie, bo formularz nie pokazuje zagnieżdżonych pól, np. posiłków.
@dataclass(frozen=True, slots=True)
class PolecenieDietyKrajowej:
    wyjazd: datetime
    powrot: datetime
    sniadania: int
    obiady: int
    kolacje: int
    calodzienne: bool


@dataclass(frozen=True, slots=True)
class PolecenieDietyZagranicznej:
    wyjazd: datetime
    powrot: datetime
    sniadania: int
    obiady: int
    kolacje: int
    calodzienne: bool
    stawka: Decimal
    waluta: str


@dataclass(frozen=True, slots=True)
class PolecenieKilometrowki:
    rok: int
    miesiac: int
    rodzaj: RodzajPojazduPracownika
    kilometry: Decimal
    stawka_umowna: Decimal | None


@dataclass(frozen=True, slots=True)
class PolecenieZapisuKilometrowki:
    osoba_id: int
    rok: int
    miesiac: int
    dzien_wyplaty: date
    rodzaj: RodzajPojazduPracownika
    kilometry: Decimal
    stawka_umowna: Decimal | None
    ewidencja_jest: bool
    pola_ust_7: bool
    potwierdzono: date | None
