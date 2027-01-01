"""Przykłady operacji pożyczek dla wspólnego testu wejść.

Wspólne wejścia budują firmę JDG, więc każdy przykład kończy się odmową o rejestrze spółki z o.o.
Wynik zapisu, listy i wycofania sprawdza test usługi na spółce z o.o.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odmowa przychodzi przed zapisem, więc przykład nie przygotowuje stanu firmy."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="cit.pozyczka_dodaj",
        opis="JDG pożycza wspólnikowi: rejestr pożyczek jest tylko dla spółki z o.o., więc zapis odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kierunek", "DLA_WSPOLNIKA"),
            ("wspolnik_nazwa", "Jan Testowy"),
            ("data", "2026-11-10"),
            ("kwota", "5000.00"),
            ("oprocentowana", "tak"),
        ),
        wynik=None,
        kod_odmowy="cit.pozyczka_tylko_spolka",
    ),
    PrzykladOperacji(
        klucz="cit.pozyczki",
        opis="JDG pyta o pożyczki na 31.12.2026: lista pożyczek ze wspólnikiem jest tylko dla spółki z o.o.",
        przygotuj=_bez_stanu,
        teksty=(("na_dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="cit.pozyczka_tylko_spolka",
    ),
    PrzykladOperacji(
        klucz="cit.pozyczka_wycofaj",
        opis="JDG wycofuje pożyczkę o numerze 999: odmowa o rejestrze przychodzi przed szukaniem numeru.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="cit.pozyczka_tylko_spolka",
    ),
)
