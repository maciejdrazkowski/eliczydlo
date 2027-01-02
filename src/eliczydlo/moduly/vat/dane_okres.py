"""Dane okresu rozliczeniowego VAT: miesiąc czy kwartał, zawiadomienie, załącznik 15, limit spółki i ostrzeżenie.

Bez SQL i bez reguł. Polecenia mają pola skalarne, bo formularz przyjmuje liczby i daty.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajOkresu(Enum):
    MIESIAC = auto()
    KWARTAL = auto()


class Droga(Enum):
    # Metoda kasowa daje kwartał bez zawiadomienia, zawiadomienie daje kwartał po złożeniu pisma.
    KASOWA = auto()
    ZAWIADOMIENIE = auto()


class ZdarzenieKwartalu(Enum):
    NARUSZENIE_PLATNOSCI = auto()
    UTRATA_PRAWA = auto()


@dataclass(frozen=True, slots=True)
class MiesiacZal15:
    miesiac: Okres
    netto: Decimal


@dataclass(frozen=True, slots=True)
class DaneLimituSpolki:
    # Sprzedaż brutto z poprzedniego roku i kurs euro z dnia z przepisu; None znaczy, że nie podano.
    sprzedaz_brutto: Decimal | None
    kurs_euro: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneOkresu:
    kwartal: Okres
    # None: firma wybrała miesiące.
    droga: Droga | None
    zawiadomienie: date | None
    # Czy ten kwartał jest pierwszym, w którym firma rozlicza się kwartalnie.
    pierwszy_kwartal: bool
    maly_podatnik: bool | None
    spolka_w_limicie: bool | None
    rejestracja: date | None
    zal15: tuple[MiesiacZal15, ...]
    importy_33a: tuple[date, ...]
    naruszenia: tuple[date, ...]
    utrata_prawa: date | None


@dataclass(frozen=True, slots=True)
class DanePowrotu:
    pierwszy_kwartalny: Okres
    od_miesiaca: Okres


@dataclass(frozen=True, slots=True)
class DaneOstrzezenia:
    sprzedaz: Decimal
    limit: Decimal


@dataclass(frozen=True, slots=True)
class OkresRozliczenia:
    # Okres, za który składa się deklarację. Dla kwartału to cały kwartał, a `z_deklaracja` mówi, czy w tym miesiącu deklaracja się składa.
    okres: Okres
    kwartalna: bool
    z_deklaracja: bool
    pierwszy_miesiac_po_utracie: bool


@dataclass(frozen=True, slots=True)
class PokazOkres:
    rok: int
    kwartal: int


@dataclass(frozen=True, slots=True)
class ZapiszZawiadomienie:
    rok: int
    kwartal: int
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapiszZdarzenie:
    rodzaj: ZdarzenieKwartalu
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapiszZal15:
    rok: int
    miesiac: int
    netto: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszZal15Brak:
    od: date
    do: date
