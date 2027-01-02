"""Przykłady operacji zwolnienia z VAT dla wspólnego testu wejść: wyłączenia ze zwolnienia i przyczyna utraty.

Dane są fikcyjne. Zapis odpowiedzi nie wymaga wierszy wstępnych, więc przykłady nie przygotowują stanu. Każdy
przykład działa na świeżej firmie, więc pierwsze oświadczenie dostaje numer 1.
"""

from __future__ import annotations

from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis odpowiedzi tworzy wpis sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY_ZWOLNIENIE: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.wylaczenia_zapisz",
        opis="Brak wyłączeń ze zwolnienia w 2027 r.: odpowiedź zostaje zapisana na cały rok.",
        przygotuj=_bez_stanu,
        teksty=(("kod", ""), ("od", "2027-01-01")),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.wylaczenia_zapisz",
        opis="Usługi doradztwa wyłączone ze zwolnienia od 1 marca do 30 czerwca 2027 r.: wpis zostaje zapisany.",
        przygotuj=_bez_stanu,
        teksty=(("kod", "DORADZTWO"), ("od", "2027-03-01"), ("do", "2027-06-30")),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.wylaczenia_zapisz",
        opis="Wyłączenie z końcem przed początkiem: odmowa, pole końca jest wskazane.",
        przygotuj=_bez_stanu,
        teksty=(("kod", "DORADZTWO"), ("od", "2027-06-01"), ("do", "2027-05-01")),
        wynik=None,
        kod_odmowy="vat.wylaczenie_zly_koniec",
    ),
    PrzykladOperacji(
        klucz="vat.przyczyna_utraty_zapisz",
        opis="Utrata zwolnienia 14 czerwca 2027 r. z powodu przekroczenia limitu sprzedaży.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2027-06-14"), ("przyczyna", "LIMIT")),
        wynik=Zapisane(id=1),
    ),
)
