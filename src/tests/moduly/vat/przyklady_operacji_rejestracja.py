"""Przykłady operacji rejestracji VAT dla wspólnego testu wejść: zdarzenie, zgłoszenie VAT-R i zmiana statusu.

Dane są fikcyjne. Zdarzenie zapisuje się bez wierszy wstępnych, a odmowy zgłoszenia i statusu nie wymagają żadnego
zapisu wcześniej. Każdy przykład działa na świeżej firmie, więc pierwsze oświadczenie dostaje numer 1.
"""

from __future__ import annotations

from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis zdarzenia tworzy wpis sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY_REJESTRACJA: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.zdarzenie_zapisz",
        opis="Utrata zwolnienia 14 czerwca 2027 r.: zdarzenie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(("zdarzenie", "UTRATA_ZWOLNIENIA"), ("dzien", "2027-06-14")),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.zgloszenie_odnotuj",
        opis="Zgłoszenie VAT-R bez wskazania zdarzenia: odmowa, program pyta, czego dotyczy zgłoszenie.",
        przygotuj=_bez_stanu,
        teksty=(("rodzaj", "VAT_R"), ("dzien", "2027-06-11"), ("sposob", "elektronicznie")),
        wynik=None,
        kod_odmowy="vat.brak_zdarzenia",
    ),
    PrzykladOperacji(
        klucz="vat.status_zmien",
        opis="Zmiana na czynnego od 14 czerwca 2027 r. bez częstotliwości JPK: odmowa, częstotliwość jest wymagana.",
        przygotuj=_bez_stanu,
        teksty=(("status", "CZYNNY"), ("od", "2027-06-14"), ("czestotliwosc", ""), ("podstawa", "VAT-R")),
        wynik=None,
        kod_odmowy="vat.brak_czestotliwosci",
    ),
)
