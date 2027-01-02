"""Przykłady operacji metody kasowej VAT dla wspólnego testu wejść: wybór, rezygnacja i sprawdzenie limitu.

Dane są fikcyjne. Firma z atrapy jest zwolniona, a w bazie nie ma sprzedaży ani okien profilu VAT, więc każdy
przykład kończy się odmową z opisu kroku N04-1-12.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Brak sprzedaży i profilu to właśnie stan, który pokazują odmowy, więc przykład nic nie przygotowuje."""


PRZYKLADY_METODA: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.metoda_kasowa_ustaw",
        opis="Wybór metody kasowej od 1.04.2027 bez sprzedaży za 2026 r.: odmowa, bo mały podatnik nie jest znany.",
        przygotuj=_bez_stanu,
        teksty=(("stosowana", "tak"), ("od", "2027-04-01")),
        wynik=None,
        kod_odmowy="vat.brak_sprzedazy_brutto",
    ),
    PrzykladOperacji(
        klucz="vat.metoda_kasowa_ustaw",
        opis="Rezygnacja z metody kasowej od 1.04.2027 w firmie bez okna profilu z metodą: odmowa.",
        przygotuj=_bez_stanu,
        teksty=(("stosowana", "nie"), ("od", "2027-04-01")),
        wynik=None,
        kod_odmowy="vat.kasowa_nie_stosowana",
    ),
    PrzykladOperacji(
        klucz="vat.kasowa_sprawdz",
        opis="Sprawdzenie limitu za 2027 r. bez sprzedaży za 2026 r.: odmowa, bo limit bierze się z małego podatnika.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2027"),),
        wynik=None,
        kod_odmowy="vat.brak_sprzedazy_brutto",
    ),
)
