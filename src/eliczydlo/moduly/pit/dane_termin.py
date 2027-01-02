"""Dane terminu i urzędu zeznania rocznego PIT: rezydencja, wyjazd za granicę i polecenia operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class Rezydencja(Enum):
    POLSKA = auto()
    WYJECHAL = auto()
    # Osoba z ograniczonym obowiązkiem podatkowym, art. 3 ust. 2a.
    OGRANICZONY = auto()


@dataclass(frozen=True, slots=True)
class WyjazdPodatnika:
    # Dzień wyjazdu z Polski.
    dzien: date
    # Wybór z art. 6 ust. 3a albo 4g lub art. 29 ust. 4: zeznanie składa się w zwykłym terminie.
    zwykly_termin_7a: bool


@dataclass(frozen=True, slots=True)
class DaneTerminuZeznania:
    rok: int
    # None oznacza, że zeznania jeszcze nie złożono.
    zlozono: date | None
    rezydencja: Rezydencja
    # None oznacza, że podatnik nie wyjeżdża.
    wyjazd: WyjazdPodatnika | None


@dataclass(frozen=True, slots=True)
class DaneUrzeduZeznania:
    rezydencja: Rezydencja
    # Urząd właściwy w dniu złożenia; None oznacza brak danych.
    urzad_w_dniu: str | None
    # Urząd w dniu przed wyjazdem.
    urzad_ostatni: str | None
    # Kod urzędu dla osób zagranicznych, wpisuje użytkownik.
    urzad_zagraniczny: str | None


@dataclass(frozen=True, slots=True)
class PokazTerminZeznania:
    rok: int
    wspolnik_id: str | None
    zlozono: date | None
    rezydencja: Rezydencja
    urzad_zagraniczny: str | None


@dataclass(frozen=True, slots=True)
class WynikTerminuZeznania:
    zdanie: str
    ostatni_dzien: str
    uznane: str
    urzad: str


@dataclass(frozen=True, slots=True)
class ZapiszWyjazd:
    rok: int
    wspolnik_id: str | None
    dzien: date
    zwykly_termin_7a: bool


@dataclass(frozen=True, slots=True)
class WynikWyjazdu:
    id: int
    zdanie: str
