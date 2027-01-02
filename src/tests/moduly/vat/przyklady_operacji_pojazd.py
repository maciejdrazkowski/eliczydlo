"""Przykłady operacji pojazdów VAT dla wspólnego testu wejść: zapis samochodu i dzień złożenia VAT-26.

Dane są fikcyjne. Zapis VAT-26 wymaga pojazdu, więc przykład z wynikiem dostaje go w wierszach wstępnych. Pierwszy
pojazd dostaje numer 1, na nim działają przykłady, które wskazują pojazd po numerze.
"""

from __future__ import annotations

from eliczydlo.moduly.vat import usluga_pojazd
from eliczydlo.moduly.vat.dane_pojazd import PodstawaPelnego, WynikZapisuPojazdu, ZapiszPojazd
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis pojazdu tworzy wiersz sam, więc przykład nie przygotowuje stanu."""


def _pojazd_zapisany(k: Kontekst) -> None:
    """Jeden czynny samochód w ewidencji, na którym działają przykłady zajętego numeru i VAT-26."""
    usluga_pojazd.zapisz_pojazd(
        k,
        ZapiszPojazd(
            nr_rejestracyjny="WA12345",
            nazwa="Skoda Octavia",
            prywatny=False,
            podstawa=PodstawaPelnego.BRAK,
            pierwszy_wydatek=None,
        ),
    )


PRZYKLADY_POJAZD: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.pojazd_zapisz",
        opis="Samochód firmowy z podstawą bez pełnego odliczenia, 50 %: wiersz zostaje zapisany pod numerem 1.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nr_rejestracyjny", "WA12345"),
            ("nazwa", "Skoda Octavia"),
            ("prywatny", "nie"),
            ("podstawa", "BRAK"),
            ("pierwszy_wydatek", ""),
        ),
        wynik=WynikZapisuPojazdu(id=1, zdanie="Zapisano pojazd WA12345."),
    ),
    PrzykladOperacji(
        klucz="vat.pojazd_zapisz",
        opis="Drugi czynny wpis tego samego numeru rejestracyjnego: odmowa, pierwszy samochód zostaje.",
        przygotuj=_pojazd_zapisany,
        teksty=(
            ("nr_rejestracyjny", "WA12345"),
            ("nazwa", "Skoda Octavia"),
            ("prywatny", "nie"),
            ("podstawa", "BRAK"),
            ("pierwszy_wydatek", ""),
        ),
        wynik=None,
        kod_odmowy="vat.pojazd_numer_zajety",
    ),
    PrzykladOperacji(
        klucz="vat.pojazd_vat26_zapisz",
        opis="VAT-26 za samochód z numerem 1, złożony 20 grudnia 2026 r. bez pierwszego wydatku: nie jest spóźniony.",
        przygotuj=_pojazd_zapisany,
        teksty=(("pojazd_id", "1"), ("dzien", "2026-12-20")),
        wynik=WynikZapisuPojazdu(id=1, zdanie="Zapisano dzień złożenia VAT-26."),
    ),
    PrzykladOperacji(
        klucz="vat.pojazd_wycofaj",
        opis="Wycofanie samochodu numer 1: numer rejestracyjny zwalnia się dla nowego wiersza.",
        przygotuj=_pojazd_zapisany,
        teksty=(("pojazd_id", "1"),),
        wynik=WynikZapisuPojazdu(id=1, zdanie="Wycofano samochód. Jego numer rejestracyjny jest wolny."),
    ),
    PrzykladOperacji(
        klucz="vat.pojazd_zmiana_wycofaj",
        opis="Cofnięcie zmiany przeznaczenia, której nie ma: odmowa, nic się nie zmienia.",
        przygotuj=_pojazd_zapisany,
        teksty=(("zmiana_id", "1"), ("powod", "Pomyłka")),
        wynik=None,
        kod_odmowy="vat.zmiana_nie_istnieje",
    ),
)
