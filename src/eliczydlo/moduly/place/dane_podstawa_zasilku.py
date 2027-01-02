"""Dane podstawy wymiaru zasiłku: miesiące z wynagrodzeniem, poprzedni zasiłek i wpisy użytkownika."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class TytulZasilku(Enum):
    # Pracownik ma wymiar etatu i płacę minimalną. Niepracownik liczy podstawę z przychodu pomniejszonego o odliczenie.
    PRACOWNIK = auto()
    NIEPRACOWNIK = auto()


@dataclass(frozen=True, slots=True)
class MiesiacPodstawy:
    """Miesiąc należności po składkach ubezpieczonego, z czasem pracy potrzebnym do wyboru sposobu liczenia."""

    miesiac: Okres
    stale: Decimal
    zmienne: Decimal
    stale_umowne: Decimal
    godziny_przepracowane: Decimal
    godziny_obowiazujace: Decimal
    dni_przepracowane: int
    dni_obowiazujace: int
    zmienne_podobnych: Decimal | None


@dataclass(frozen=True, slots=True)
class PoprzedniZasilek:
    """Poprzedni zasiłek z tej samej umowy. Jego podstawa jest już po odliczeniu."""

    koniec: date
    podstawa: Decimal


@dataclass(frozen=True, slots=True)
class DanePodstawyZasilku:
    tytul: TytulZasilku
    miesiace: tuple[MiesiacPodstawy, ...]
    kwartalne: Decimal
    roczne: Decimal
    wynagrodzenie_pelnego_miesiaca: Decimal | None
    pelny_etat: bool
    minimalne_ma_zastosowanie: bool
    poprzedni: PoprzedniZasilek | None


@dataclass(frozen=True, slots=True)
class UzupelnienieMiesiaca:
    """Wpisy użytkownika do miesiąca. Pole `None` bierze wartość z listy płac, jeśli lista ją ma."""

    miesiac: Okres
    stale_umowne: Decimal | None
    zmienne: Decimal | None
    godziny_przepracowane: Decimal | None
    godziny_obowiazujace: Decimal | None
    dni_przepracowane: int | None
    dni_obowiazujace: int | None
    zmienne_podobnych: Decimal | None


@dataclass(frozen=True, slots=True)
class UzupelnieniePodstawy:
    """Polecenie podstawy. Pola `None` znaczą, że użytkownik ich nie wpisał."""

    miesiace: tuple[UzupelnienieMiesiaca, ...]
    wynagrodzenie_pelnego_miesiaca: Decimal | None
    kwartalne: Decimal | None
    roczne: Decimal | None
    minimalne_ma_zastosowanie: bool | None
