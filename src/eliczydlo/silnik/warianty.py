"""Warianty: każdy liczony osobno. Odmowa jednego wariantu nie przerywa pozostałych."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class Wariant:
    kod: str
    nazwa: str
    cechy: Cechy


@dataclass(frozen=True, slots=True)
class WynikWariantu:
    wariant: Wariant
    obliczenie: Obliczenie | None
    odmowa: OpisOdmowy | None

    def __post_init__(self) -> None:
        # Wariant albo ma obliczenie, albo odmowę. Oba naraz i żadne z nich to błąd programu, bo zestawienie by kłamało.
        if (self.obliczenie is None) == (self.odmowa is None):
            raise ValueError(f"Wynik wariantu {self.wariant.kod} ma być obliczeniem albo odmową, dokładnie jednym.")


def policz_warianty(licz: Callable[[Wariant], Obliczenie], warianty: tuple[Wariant, ...]) -> tuple[WynikWariantu, ...]:
    wyniki: list[WynikWariantu] = []
    for wariant in warianty:
        # Tylko `Odmowa` zamienia się w wynik wariantu. Inny wyjątek to błąd programu i przerywa liczenie.
        try:
            obliczenie = licz(wariant)
        except Odmowa as odmowa:
            wyniki.append(WynikWariantu(wariant, None, odmowa.opis()))
        else:
            wyniki.append(WynikWariantu(wariant, obliczenie, None))
    return tuple(wyniki)
