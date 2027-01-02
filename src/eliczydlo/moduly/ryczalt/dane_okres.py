"""Dane reguł okresu ryczałtu: prawo do kwartalnych wpłat, ryczałt za okres i termin wpłaty.

Usługa podaje przychody, kurs i stan zawieszenia. Reguła nie czyta bazy ani zegara, więc każdy dzień i każda kwota
są wejściem.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.silnik.okres import Okno, Okres


@dataclass(frozen=True, slots=True)
class PrzychodPoprzedni:
    # Działalność własna albo jedna spółka, w złotych. Każda pozycja porównuje się z limitem osobno.
    nazwa: str
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DaneKwartalu:
    rok: Okres
    # Rozpoczęcie działalności w roku daje prawo bez przychodów i kursu, bo tak stanowi pierwszy człon art. 21 ust. 1b.
    rozpoczecie_w_roku: bool
    przychody: tuple[PrzychodPoprzedni, ...]
    # Oświadczenie o kompletności przychodu z poprzedniego roku. None oznacza brak odpowiedzi.
    kompletne: bool | None
    # Średni kurs euro NBP z dnia wskazanego w art. 4 ust. 2. None oznacza, że kursu nie ma.
    kurs: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneZaOkres:
    okres: Okres
    # Przychód każdej części już po zatorach. Stawka pochodzi z punktu art. 12 ust. 1, którego dotyczy część.
    czesci: tuple[CzescRyczaltu, ...]


@dataclass(frozen=True, slots=True)
class DaneTerminu:
    okres: Okres
    sposob: SposobWplat
    # Okno zawieszenia wykonywania działalności. Gdy `do` jest None, zawieszenie trwa.
    zawieszenie: Okno | None
