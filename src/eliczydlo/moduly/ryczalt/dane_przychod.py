"""Dane wejściowe przychodu ryczałtu: udział wspólnika w spółce i wpis z dowodu.

Kwoty są w złotych w `Decimal`. Udział to licznik i mianownik, jak w umowie spółki, a nie wartość dziesiętna.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneUdzialu:
    przychod: Decimal
    udzial_licznik: int
    udzial_mianownik: int


@dataclass(frozen=True, slots=True)
class DaneWpisu:
    kwota_dowodu: Decimal
    # `None` znaczy, że pola nie wpisano. Zero to już wpisany VAT, więc oba przypadki trzeba odróżnić.
    vat_nalezny: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneTerminuWpisu:
    data_uzyskania: date
    # Data wpisu z kolumny ewidencji. Ustawia ją zegar usługi, a reguła tylko ją porównuje z terminem.
    data_wpisu: date


@dataclass(frozen=True, slots=True)
class DaneRzetelnosci:
    # Błędne albo brakujące wpisy z formularza i przychód z ewidencji za rok, oba w złotych.
    bledne_wpisy: Decimal
    przychod_ewidencji: Decimal


@dataclass(frozen=True, slots=True)
class DaneZmniejszenia:
    zmniejszenie: Decimal
    przychod_punktu: Decimal
    przychod_innych_punktow: Decimal
    # `None` znaczy, że punktu reszty nie wskazano. Zero to wskazany punkt bez przychodu, więc oba przypadki są różne.
    przychod_punktu_reszty: Decimal | None
