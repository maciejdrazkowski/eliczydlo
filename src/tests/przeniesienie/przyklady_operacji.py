"""Przykłady operacji przeniesienia dla wspólnego testu wejść (FB-7).

Harness zdejmuje nową bazę firmy po przygotowaniu, więc firma jest w stanie „brak” i każda operacja
odmawia przed zmianą czegokolwiek. Udany przebieg przełączenia, cofnięcia i odtworzenia sprawdzają testy
samych operacji, bo wejścia nie mają tu starej bazy z kopią do przełączenia.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Firma nie ma przeniesienia, więc przykład nie przygotowuje stanu."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="przeniesienie.sprawdz",
        opis="Firma bez starej bazy: sprawdzenia nie ma z czego zbudować.",
        przygotuj=_bez_stanu,
        teksty=(("podglad", "nie"), ("wybory.0.sprawa", "brak"), ("wybory.0.wybor", "tak"), ("wybory.0.powod", "Próba.")),
        wynik=None,
        kod_odmowy="przeniesienie.nie_przelaczona",
    ),
    PrzykladOperacji(
        klucz="przeniesienie.zatwierdz",
        opis="Firma bez starej bazy: nie ma raportu, więc zgody nie ma na co dać.",
        przygotuj=_bez_stanu,
        teksty=(("skrot", "brak"), ("wybory.0.sprawa", "brak"), ("wybory.0.wybor", "tak"), ("wybory.0.powod", "Próba.")),
        wynik=None,
        kod_odmowy="przeniesienie.nie_przelaczona",
    ),
    PrzykladOperacji(
        klucz="przeniesienie.wykonaj",
        opis="Firma bez starej bazy: nie ma zgody, więc przełączenia nie ma.",
        przygotuj=_bez_stanu,
        teksty=(("skrot_raportu", "brak"),),
        wynik=None,
        kod_odmowy="przeniesienie.nie_przelaczona",
    ),
    PrzykladOperacji(
        klucz="przeniesienie.cofnij",
        opis="Firma bez nowych ksiąg: nie ma czego cofać.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="przeniesienie.nie_przelaczona",
    ),
    PrzykladOperacji(
        klucz="przeniesienie.odtworz_kopie",
        opis="Firma bez katalogu kopii: wskazana kopia nie istnieje.",
        przygotuj=_bez_stanu,
        teksty=(("kopia", "ksiegi-kopia-2026-12-15T10-00-00-000000Z.sqlite"),),
        wynik=None,
        kod_odmowy="przeniesienie.kopia_nieznana",
    ),
)
