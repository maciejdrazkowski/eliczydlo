"""Przykłady operacji oświadczenia banku o rachunku dla wspólnego testu wejść.

Dane są fikcyjne, a numer rachunku przechodzi kontrolę sumy. Zapis oświadczenia nie wymaga wierszy wstępnych, więc
przykłady nie przygotowują stanu. Każdy przykład działa na świeżej firmie, więc pierwsze oświadczenie dostaje numer 1.
"""

from __future__ import annotations

from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis oświadczenia tworzy wpis sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY_PRZELEW: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.rachunek_banku_zapisz",
        opis="Bank podał, że rachunek jest z informacją z art. 117ba § 3 pkt 3 Ordynacji, od 1 stycznia 2027 r.",
        przygotuj=_bez_stanu,
        teksty=(("rachunek", "PL61109010140000071219812874"), ("od", "2027-01-01"), ("z_informacja", "tak")),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.rachunek_banku_zapisz",
        opis="Bank nie podał informacji o rachunku: oświadczenie zostaje zapisane z odpowiedzią nie.",
        przygotuj=_bez_stanu,
        teksty=(("rachunek", "PL61109010140000071219812874"), ("od", "2027-01-01"), ("z_informacja", "nie")),
        wynik=Zapisane(id=1),
    ),
)
