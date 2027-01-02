"""Przykłady operacji nieodpłatnych przekazań VAT dla wspólnego testu wejść: zapis i cofnięcie.

Dane są fikcyjne. Firma zwolniona z VAT nie nalicza podatku od przekazania, więc zapis odmawia, zanim cokolwiek
zapisze. Cofnięcie bez wskazania prezentu i wpisu odmawia przed jakimkolwiek zapisem.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odmowa przychodzi przed zapisem, więc przykład nie przygotowuje stanu."""


PRZYKLADY_PRZEKAZANIE: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.przekazanie_dodaj",
        opis="Darowizna towaru 500 zł dla firmy zwolnionej z VAT: odmowa, podatku nie nalicza się.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "TOWAR_DAROWIZNA"),
            ("dzien", "2026-12-20"),
            ("opis", "Darowizna towaru na cele charytatywne"),
            ("osoba", ""),
            ("wartosc", "500.00"),
            ("cena_jednostkowa", ""),
            ("cel_firmowy", "tak"),
            ("prawo_do_odliczenia", ""),
            ("probka_spelnia_warunki", ""),
            ("pojazd_50", "nie"),
            ("stawka", "PODSTAWOWA"),
        ),
        wynik=None,
        kod_odmowy="vat.przekazanie_zwolniony",
    ),
    PrzykladOperacji(
        klucz="vat.przekazanie_cofnij",
        opis="Cofnięcie bez numeru prezentu i bez numeru wpisu: odmowa, trzeba wskazać dokładnie jedno.",
        przygotuj=_bez_stanu,
        teksty=(("prezent_id", ""), ("wpis_id", ""), ("powod", "Pomyłka w dokumencie")),
        wynik=None,
        kod_odmowy="vat.przekazanie_wskazanie",
    ),
)
