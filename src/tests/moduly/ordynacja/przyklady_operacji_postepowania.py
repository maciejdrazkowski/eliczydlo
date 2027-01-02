"""Przykłady operacji kontroli, postępowań i kontroli celno-skarbowych modułu ordynacji.

Wpisy są fikcyjne: firma przykładowa, organ z nazwy zastępczej. Odmowa z nieistniejącym numerem wpisu nie potrzebuje
stanu firmy, bo usługa sprawdza numer przed wszystkim innym. Przykłady z wynikiem zaczynają się od pustej listy.
"""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_kontrola_kas import ListaKontroliKas
from eliczydlo.moduly.ordynacja.dane_postepowania import ListaPostepowan
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis wpisu tworzy go sam, a przykłady odmów szukają wpisu, którego nie ma."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.postepowanie_dodaj",
        opis="Postępowanie za okres od maja do marca: koniec okresu jest przed początkiem, program odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "POSTEPOWANIE"),
            ("organ", "Urząd Skarbowy w Przykładowie"),
            ("podatek", "VAT"),
            ("od_miesiaca", "2026-05"),
            ("do_miesiaca", "2026-03"),
            ("wszczeto", "2026-04-01"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.postepowanie_okres",
    ),
    PrzykladOperacji(
        klucz="ordynacja.postepowanie_zakoncz",
        opis="Wpis o numerze 999, którego nie ma: odmowa, nic nie zostaje zakończone.",
        przygotuj=_bez_stanu,
        teksty=(("postepowanie_id", "999"), ("zakonczono", "2026-03-01")),
        wynik=None,
        kod_odmowy="ordynacja.postepowanie_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.postepowanie_wznow",
        opis="Wpis o numerze 999, którego nie ma: odmowa, nic nie zostaje wznowione.",
        przygotuj=_bez_stanu,
        teksty=(("postepowanie_id", "999"), ("powod", "Pomyłka w dacie zakończenia.")),
        wynik=None,
        kod_odmowy="ordynacja.postepowanie_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.postepowanie_doreczenie",
        opis="Doręczenie przy wpisie o numerze 999: odmowa, bo wpisu nie ma na liście.",
        przygotuj=_bez_stanu,
        teksty=(("postepowanie_id", "999"), ("doreczono", "2026-03-01")),
        wynik=None,
        kod_odmowy="ordynacja.postepowanie_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.postepowanie_wycofaj",
        opis="Wycofanie wpisu o numerze 999: odmowa, nic nie zostaje zdjęte z listy.",
        przygotuj=_bez_stanu,
        teksty=(("postepowanie_id", "999"), ("powod", "Wpis założony dwa razy.")),
        wynik=None,
        kod_odmowy="ordynacja.postepowanie_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.postepowania",
        opis="Firma bez kontroli i postępowań: lista jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=ListaPostepowan(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.kontrola_kas_dodaj",
        opis="Kontrola celno-skarbowa z miesiącem zapisanym z ukośnikiem: odmowa, miesiąc ma postać RRRR-MM.",
        przygotuj=_bez_stanu,
        teksty=(
            ("podatek", "VAT"),
            ("od_miesiaca", "2026/05"),
            ("do_miesiaca", "2026-06"),
            ("organ", "Urząd Celno-Skarbowy w Przykładowie"),
            ("doreczono_upowaznienie", "2026-02-01"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.kontrola_kas_miesiac",
    ),
    PrzykladOperacji(
        klucz="ordynacja.kontrola_kas_zakoncz",
        opis="Zakończenie kontroli o numerze 999, której nie ma: odmowa, nic nie zostaje zakończone.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kontrola_id", "999"),
            ("zakonczono", "2026-03-01"),
            ("koniec", "WYNIK"),
            ("nieprawidlowosci", "tak"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.kontrola_kas_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.kontrola_kas_uzupelnij",
        opis="Uzupełnienie kontroli o numerze 999, której nie ma: odmowa, nic nie zostaje uzupełnione.",
        przygotuj=_bez_stanu,
        teksty=(("kontrola_id", "999"), ("uwzgledniono", "2026-03-01")),
        wynik=None,
        kod_odmowy="ordynacja.kontrola_kas_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.kontrola_kas_wycofaj",
        opis="Wycofanie kontroli o numerze 999, której nie ma: odmowa, nic nie zostaje zdjęte z listy.",
        przygotuj=_bez_stanu,
        teksty=(("kontrola_id", "999"), ("powod", "Wpis założony dwa razy.")),
        wynik=None,
        kod_odmowy="ordynacja.kontrola_kas_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.kontrole_kas",
        opis="Firma bez kontroli celno-skarbowych: lista jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=ListaKontroliKas(wiersze=(), uwagi=()),
    ),
)
