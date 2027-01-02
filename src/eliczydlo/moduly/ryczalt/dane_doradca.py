"""Dane funkcji dla doradcy: podatek od podanych kwot i limit przychodu ryczałtu na następny rok.

Wołający podaje gotowe kwoty. Usługa sama z nich nic nie zapisuje.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki


@dataclass(frozen=True, slots=True)
class DaneOdDanych:
    stawka: DaneStawki
    # Gotowa kwota do odjęcia od przychodu. Połowę składki zdrowotnej wylicza wołający, a nie ta reguła.
    odliczenia: Decimal


@dataclass(frozen=True, slots=True)
class DaneLimitu:
    # Przychód firmy od 1 stycznia do dnia liczenia. Ewidencja jest całej firmy, przed udziałem.
    przychod: Decimal
    # Tak, gdy każda część roku jest w ewidencji ryczałtu. Nie, gdy część roku jest w innej księdze.
    tylko_ewidencja: bool
    # Średni kurs euro NBP i dzień tabeli, z której kurs pochodzi. None, gdy kursu nie ma.
    kurs: Decimal | None
    dzien_kursu: date | None
