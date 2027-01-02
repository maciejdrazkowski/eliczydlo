"""Przykłady operacji pism od organów i zgód na doręczenia w e-US modułu ordynacji.

Pisma i odpowiedzi mają numery, których przykład nie zakłada, więc odmowy biorą numer 999. Zgody mają stan, który
przykład przygotowuje przez usługę zgody, żeby wycofanie miało co zakończyć.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja import usluga_pisma
from eliczydlo.moduly.ordynacja.dane_pisma import ListaPisma, WycofajZgode, ZapisanaZgoda, ZapiszZgode
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis pisma i odpowiedzi tworzy wiersz sam, więc przykład nie przygotowuje stanu."""


def _zgoda_od_5_stycznia(k: Kontekst) -> None:
    # Zgoda musi być zapisana przed jej wycofaniem, więc przykład zapisuje ją przez usługę zgody
    usluga_pisma.zapisz_zgode(k, ZapiszZgode(od=date(2026, 1, 5)))


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.pismo_zapisz",
        opis="Pismo z urzędu z zaznaczonym terminem w dniach, ale bez liczby dni: odmowa, termin wymaga obu pól.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nadawca", "KAS"),
            ("organ", "Urząd Skarbowy w Przykładowie"),
            ("znak", "ZD-1.2026"),
            ("sposob", "DO_RAK"),
            ("data_zdarzenia", "2026-03-02"),
            ("automatyczne", "nie"),
            ("obowiazek_konta", "tak"),
            ("termin_jednostka", "DNI"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.termin_poza_zakresem",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pismo_odpowiedz",
        opis="Odpowiedź na pismo o numerze 999, którego nie ma: odmowa, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(
            ("pismo_id", "999"),
            ("sposob", "E_US"),
            ("znak", "ODP-1.2026"),
            ("data_zdarzenia", "2026-03-10"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.pismo_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.odpowiedz_dowod",
        opis="Dowód otrzymania dla pisma 999, na które nie zapisano odpowiedzi: odmowa, najpierw trzeba zapisać odpowiedź.",
        przygotuj=_bez_stanu,
        teksty=(("pismo_id", "999"), ("dowod_otrzymania", "2026-03-12")),
        wynik=None,
        kod_odmowy="ordynacja.pismo_bez_odpowiedzi",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pismo_odbierz",
        opis="Dzień odbioru pisma o numerze 999, którego nie ma: odmowa, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(("pismo_id", "999"), ("dzien", "2026-03-05")),
        wynik=None,
        kod_odmowy="ordynacja.pismo_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pismo_zalatw",
        opis="Załatwienie pisma o numerze 999, którego nie ma: odmowa, nic nie zostaje załatwione.",
        przygotuj=_bez_stanu,
        teksty=(("pismo_id", "999"), ("powod", "Sprawa zamknięta bez odpowiedzi.")),
        wynik=None,
        kod_odmowy="ordynacja.pismo_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pismo_wycofaj",
        opis="Wycofanie wpisu o numerze 999, którego nie ma: odmowa, nic nie zostaje zdjęte z listy.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Wpis założony dwa razy.")),
        wynik=None,
        kod_odmowy="ordynacja.pismo_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pisma",
        opis="Firma bez pism od organów: lista jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=ListaPisma(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.zgoda_e_us_zapisz",
        opis="Zgoda na doręczenia w e-US od 5 stycznia 2026: zgoda zostaje zapisana od tego dnia.",
        przygotuj=_bez_stanu,
        teksty=(("od", "2026-01-05"),),
        wynik=ZapisanaZgoda(dzien=date(2026, 1, 5)),
    ),
    PrzykladOperacji(
        klucz="ordynacja.zgoda_e_us_wycofaj",
        opis="Wycofanie zgody w e-US ostatnim dniem 30 czerwca 2026: zgoda zapisana od 5 stycznia kończy się tego dnia.",
        przygotuj=_zgoda_od_5_stycznia,
        teksty=(("dzien", "2026-06-30"),),
        wynik=ZapisanaZgoda(dzien=date(2026, 6, 30)),
    ),
)
