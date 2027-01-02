"""Dane trzech wyborów ryczałtu z N02-1-3: stawki zastępczej, wolnego zawodu i zwolnienia z art. 10.

Formularz podaje punkty, kod zawodu albo kod zwolnienia. Reguła nie czyta bazy.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt


@dataclass(frozen=True, slots=True)
class DaneZastepcza:
    # Punkty, z których firma ma przychody w tym wpisie. Powtórzony punkt nie zmienia wyniku.
    punkty: tuple[Punkt, ...]
    # Brak odpowiedzi zatrzymuje wybór, bo bez niej nie wiadomo, czy stawka to 8,5 %. Brak nie znaczy „nie”.
    ewidencja_dla_kazdego_rodzaju: bool | None


@dataclass(frozen=True, slots=True)
class DaneZawodu:
    zawod: str
    # Brak odpowiedzi zatrzymuje wybór, bo od niej zależy, czy zawód jest wolny. Brak nie znaczy „nie”.
    zatrudnia_do_istoty_zawodu: bool | None


@dataclass(frozen=True, slots=True)
class DaneZwolnieniaArt10:
    # Numer punktu z art. 21 ust. 1 PIT, np. "129".
    kod: str
    przychod: Decimal
