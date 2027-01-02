"""Dane terminów ZUS właściciela: płatnik składek, zdarzenia zgłoszeń i początek chorobowego."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class Platnik(Enum):
    # Firma płaci składki za pracowników i zleceniobiorców, wspólnik za siebie i swoich współpracujących.
    FIRMA = auto()
    WLASCICIEL = auto()


@dataclass(frozen=True, slots=True)
class PlatnikSkladek:
    rodzaj: Platnik
    # Wymagane przy wspólniku, pusta przy firmie. Zgodność sprawdza `usluga_terminy.sprawdz_platnika`.
    osoba_id: int | None


@dataclass(frozen=True, slots=True)
class DaneTerminu:
    platnik: Platnik
    miesiac: Okres


class Zdarzenie(Enum):
    POWSTANIE_OBOWIAZKU = auto()
    WYGASNIECIE_TYTULU = auto()
    ZMIANA_DANYCH = auto()
    ZMIANA_TYTULU = auto()


class DrogaZgloszenia(Enum):
    CEIDG_ALBO_ZUS = auto()
    ZUS = auto()
    URZAD_SKARBOWY = auto()


@dataclass(frozen=True, slots=True)
class DaneZgloszenia:
    zdarzenie: Zdarzenie
    dzien: date
    # Mały ZUS Plus zmienia termin tylko przy powstaniu obowiązku albo zmianie tytułu.
    mzp: bool


@dataclass(frozen=True, slots=True)
class DaneTerminuMzp:
    zmiana: date


@dataclass(frozen=True, slots=True)
class DaneChorobowego:
    powstanie: date
    zlozono: date
    wskazany_dzien: date
    mzp_od_stycznia: bool
