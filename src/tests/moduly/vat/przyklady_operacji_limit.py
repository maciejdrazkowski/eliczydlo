"""Przykłady operacji limitu zwolnienia z VAT dla wspólnego testu wejść: sprzedaż, jej rodzaj i dzień początku.

Dane są fikcyjne. Zegar testów stoi na 31.12.2026, więc sprzedaż z 2027 r. jest z przyszłości i odmawia. Każdy
przykład działa na świeżej firmie, więc pierwszy wpis dostaje numer 1.
"""

from __future__ import annotations

from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis sprzedaży tworzy wiersz sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY_LIMIT: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.sprzedaz_bez_faktur_zapisz",
        opis="Sprzedaż krajowa bez faktury z 15.12.2026 na 1 000,00 zł: wpis zostaje zapisany.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-12-15"),
            ("rodzaj", "SPRZEDAZ_KRAJOWA"),
            ("kwota", "1000.00"),
            ("powiazany_zaniza", "nie"),
        ),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.sprzedaz_bez_faktur_zapisz",
        opis="Sprzedaż z datą 5.01.2027, czyli po dzisiejszym dniu: odmowa, pole dnia jest wskazane.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2027-01-05"),
            ("rodzaj", "SPRZEDAZ_KRAJOWA"),
            ("kwota", "1000.00"),
            ("powiazany_zaniza", "nie"),
        ),
        wynik=None,
        kod_odmowy="vat.sprzedaz_z_przyszlosci",
    ),
    PrzykladOperacji(
        klucz="vat.sprzedaz_roku_zapisz",
        opis="Sprzedaż za 2026 r. jedną kwotą 1 000 000,00 zł, bez końca, czyli za cały rok: zapis przechodzi.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("kwota", "1000000.00")),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.sprzedaz_roku_zapisz",
        opis="Koniec sumy 31.01.2027 w roku 2026: odmowa, koniec ma wypaść w tym samym roku.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("do", "2027-01-31"), ("kwota", "1000000.00")),
        wynik=None,
        kod_odmowy="vat.sprzedaz_roku_inny_rok",
    ),
    PrzykladOperacji(
        klucz="vat.rozpoczecie_zapisz",
        opis="Pierwsza sprzedaż 1 marca 2026 r.: dzień zostaje zapisany.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-03-01"),),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.rozpoczecie_zapisz",
        opis="Bez dnia: firma sprzedawała wcześniej, oświadczenie zostaje zapisane na 1 stycznia bieżącego roku.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", ""),),
        wynik=Zapisane(id=1),
    ),
    PrzykladOperacji(
        klucz="vat.rozpoczecie_zapisz",
        opis="Pierwsza sprzedaż z datą 5.01.2027: odmowa, dzień jest z przyszłości.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2027-01-05"),),
        wynik=None,
        kod_odmowy="vat.sprzedaz_z_przyszlosci",
    ),
    PrzykladOperacji(
        klucz="vat.sprzedaz_oznacz",
        opis="Źródło bez numeru faktury albo wpisu nie wskazuje żadnej sprzedaży: odmowa przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(("zrodlo", "faktura"), ("rodzaj", "SPRZEDAZ_KRAJOWA")),
        wynik=None,
        kod_odmowy="vat.brak_sprzedazy_do_oznaczenia",
    ),
    PrzykladOperacji(
        klucz="vat.sprzedaz_oznaczenie_cofnij",
        opis="Cofnięcie oznaczenia, którego nie ma w firmie: odmowa, nic nie zostaje cofnięte.",
        przygotuj=_bez_stanu,
        teksty=(("oznaczenie_id", "999"), ("powod", "Oznaczono źle")),
        wynik=None,
        kod_odmowy="vat.brak_sprzedazy_do_oznaczenia",
    ),
)
