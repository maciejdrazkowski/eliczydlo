"""Przykłady operacji wniosków o interpretację, sprawozdania o terminach zapłaty, spraw rocznych i kalendarza modułu ordynacji.

Dane są fikcyjne. Lista wniosków w firmie bez wniosków jest pusta. Odmowy szukają numeru wniosku, którego nie ma, albo
roku z przyszłości, albo zakresu dat, który się nie zaczyna przed końcem.
"""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_interpretacja import ListaInterpretacji
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odczyty i odmowy nie potrzebują stanu firmy: szukają numeru albo roku, których nie ma."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.interpretacje",
        opis="Firma bez wniosków o interpretację: lista jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=ListaInterpretacji(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.interpretacja_dodaj",
        opis="Wniosek z liczbą dni wyłączonych 400: odmowa, od 0 do 366 dni, a nie jakaś data.",
        przygotuj=_bez_stanu,
        teksty=(
            ("znak", "ZK-1.2026"),
            ("zakres", "Stawka VAT na usługi"),
            ("zlozono", "2026-03-01"),
            ("stany_faktyczne", "1"),
            ("dni_wylaczone", "400"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.dni_wylaczone_zakres",
    ),
    PrzykladOperacji(
        klucz="ordynacja.interpretacja_uzupelnij",
        opis="Uzupełnienie wniosku o numerze 999, którego nie ma: odmowa, nic nie zostaje uzupełnione.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("dni_wylaczone", "0")),
        wynik=None,
        kod_odmowy="ordynacja.interpretacja_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.interpretacja_zamknij",
        opis="Zamknięcie wniosku o numerze 999, którego nie ma: odmowa, nic nie zostaje zamknięte.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("zamkniecie", "BEZ_ROZPATRZENIA"), ("dzien", "2026-03-01")),
        wynik=None,
        kod_odmowy="ordynacja.interpretacja_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.interpretacja_wycofaj",
        opis="Wycofanie wniosku o numerze 999, którego nie ma: odmowa, nic nie zostaje wycofane.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Wniosek złożono dwa razy.")),
        wynik=None,
        kod_odmowy="ordynacja.interpretacja_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.sprawozdanie_oznacz",
        opis="Odpowiedź za rok 2099, którego lista jeszcze nie ma: odmowa, wpisz rok, w którym podano dane.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2099"), ("na_liscie", "tak"), ("wylaczony", "nie")),
        wynik=None,
        kod_odmowy="ordynacja.sprawozdanie_przyszly_rok",
    ),
    PrzykladOperacji(
        klucz="ordynacja.sprawy_roczne",
        opis="Sprawy za rok 2099, który się jeszcze nie zaczął: odmowa, wybierz bieżący albo zakończony rok.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2099"),),
        wynik=None,
        kod_odmowy="ordynacja.rok_przyszly",
    ),
    PrzykladOperacji(
        klucz="ordynacja.kalendarz_ics",
        opis="Kalendarz od 31.12.2026 do 1.01.2026: odmowa, koniec okresu jest przed początkiem.",
        przygotuj=_bez_stanu,
        teksty=(("od", "2026-12-31"), ("do", "2026-01-01"), ("mimo_brakow", "nie")),
        wynik=None,
        kod_odmowy="ordynacja.kalendarz_okres",
    ),
)
