"""Przykłady operacji proporcji VAT dla wspólnego testu wejść: liczenie i zapis proporcji za rok.

Dane są fikcyjne. Firma w przykładzie jest zwolniona z VAT, więc proporcja za rok nie ma dnia czynności i odmawia,
zanim cokolwiek policzy. Wynik z liczeniem wymaga firmy czynnej, której ten przykład nie ma.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odmowa przychodzi przed zapisem, więc przykład nie przygotowuje stanu."""


_TEKSTY_PROPORCJI: tuple[tuple[str, str], ...] = (
    ("rok", "2026"),
    ("rodzaj", "SPRZEDAZ"),
    ("cel", "ZAKONCZONY_ROK"),
    ("licznik", "1000.00"),
    ("mianownik", "2000.00"),
    ("niereprezentatywna", "nie"),
    ("uproszczenie", "nie"),
)

PRZYKLADY_PROPORCJA: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.proporcja_policz",
        opis="Firma zwolniona z VAT nie ma dnia czynności w roku, więc proporcja za 2026 r. odmawia.",
        przygotuj=_bez_stanu,
        teksty=_TEKSTY_PROPORCJI,
        wynik=None,
        kod_odmowy="vat.tylko_czynny",
    ),
    PrzykladOperacji(
        klucz="vat.proporcja_zapisz",
        opis="Firma zwolniona z VAT nie zapisze proporcji za 2026 r., bo nie była czynnym podatnikiem.",
        przygotuj=_bez_stanu,
        teksty=_TEKSTY_PROPORCJI,
        wynik=None,
        kod_odmowy="vat.tylko_czynny",
    ),
)
