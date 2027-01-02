"""Przykłady operacji stanu VAT-UE dla wspólnego testu wejść: zapis wyjaśnienia do informacji za miesiąc.

Dane są fikcyjne. Wyjaśnienie zapisuje się bez wierszy wstępnych. Wynik to numer zapisanego oświadczenia, a pierwsze
oświadczenie w świeżej firmie dostaje numer 1.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis wyjaśnienia tworzy oświadczenie sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY_STAN_UE: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.ue_wyjasnij",
        opis="Informacja VAT-UE za grudzień 2026 r. złożona po terminie: wyjaśnienie zostaje zapisane pod numerem 1.",
        przygotuj=_bez_stanu,
        teksty=(
            ("miesiac", "2026-12"),
            ("dzien", "2026-12-20"),
            ("opis", "Informacja została złożona po terminie z powodu błędu w numerze kontrahenta."),
        ),
        wynik=1,
    ),
)
