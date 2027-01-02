"""Dane do składki zdrowotnej właściciela: zwolnienia z art. 82 ust. 8 do 9b, składka kwotowa z art. 81 ust. 2ya i 2za oraz składka ryczałtu z art. 81 ust. 2e do 2h."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class StopienNiepelnosprawnosci(Enum):
    BRAK = auto()
    LEKKI = auto()
    UMIARKOWANY = auto()
    ZNACZNY = auto()


@dataclass(frozen=True, slots=True)
class DaneZwolnienia:
    miesiac: Okres
    # Emerytura albo renta za miesiąc. Brak pobierania to `None`, bo wtedy warunek art. 82 ust. 8 nie dotyczy osoby.
    swiadczenie: Decimal | None
    # Stopień obowiązuje przez cały miesiąc, więc jeden wpis wystarcza.
    stopien: StopienNiepelnosprawnosci
    # Zasiłek macierzyński miesięcznie. `None` znaczy, że zasiłku nie pobiera.
    zasilek: Decimal | None
    # Podstawa składek społecznych z etatu. `None` znaczy, że osoba nie jest pracownikiem.
    podstawa_etatu: Decimal | None
    # Przychód z działalności w tym miesiącu. `None` znaczy, że nie wiadomo, więc nie da się ocenić zwolnienia.
    przychod: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneKwotowe:
    miesiac: Okres
    # Wynik zwolnienia z zasiłkiem: gdy `True`, składka kwotowa się nie liczy, a `powod_zwolnienia` trafia do wyniku.
    zwolniony: bool
    powod_zwolnienia: str


@dataclass(frozen=True, slots=True)
class PrzychodyRyczaltu:
    # Przychody od 1 stycznia roku, ze wszystkich działalności tej osoby, po udziale wspólnika.
    przychody: Decimal
    # Cztery wyłączenia z art. 81 ust. 2zd. Są rozłączne i zawarte w `przychody`.
    zbycie: Decimal
    zawieszenie: Decimal
    miesiace_zwolnione: Decimal
    bez_podatku: Decimal
    # Składki społeczne zapłacone i nieodliczone gdzie indziej, bez składek z miesięcy zwolnionych (art. 81 ust. 2g).
    skladki: Decimal


@dataclass(frozen=True, slots=True)
class DaneSkladkiRyczaltowej:
    miesiac: Okres
    biezace: PrzychodyRyczaltu
    # Podany tylko po oświadczeniu z art. 81 ust. 2h. Wtedy do progów liczy się przychód poprzedniego roku.
    poprzedni_rok: PrzychodyRyczaltu | None
    zwolniony: bool
    powod_zwolnienia: str


@dataclass(frozen=True, slots=True)
class MiesiacDochodu:
    miesiac: Okres
    # Przychody i koszty całe, po udziale wspólnika. Wyłączenia są zawarte w tych kwotach.
    przychody: Decimal
    koszty: Decimal
    # Końcowy minus początkowy remanent, zero gdy nie robiono spisu.
    roznica_remanentu: Decimal
    przychody_zbycia: Decimal
    koszty_zbycia: Decimal
    # Odpisy zbytych środków zaliczone do kosztów przed 1.01.2022.
    odpisy_sprzed_2022: Decimal
    przychody_zawieszenia: Decimal
    koszty_zawieszenia: Decimal
    # Przychody i koszty wolne od PIT, których wyjątek nie obejmuje.
    przychody_bez_podatku: Decimal
    koszty_bez_podatku: Decimal
    # Przychody i koszty innych działalności tej osoby.
    inne_przychody: Decimal
    inne_koszty: Decimal
    # Składki społeczne zapłacone w miesiącu, nieujęte w kosztach.
    skladki: Decimal
    # Miesiąc zwolniony z art. 82 ust. 8 do 9a nie wchodzi do dochodu.
    zwolniony: bool


@dataclass(frozen=True, slots=True)
class DaneSkladkiDochodowej:
    miesiac: Okres
    # Miesiące z tytułem od początku roku składkowego do miesiąca poprzedniego. Pusta krotka to pierwszy miesiąc
    # działalności albo styczeń po zmianie formy. Dla stycznia to cały poprzedni rok.
    miesiace: tuple[MiesiacDochodu, ...]
    # Limit zaliczki na podatek, obowiązuje tylko przy skali. Przy podatku liniowym brak limitu to `None`.
    limit_zaliczki: Decimal | None
    zwolniony: bool
    powod_zwolnienia: str
