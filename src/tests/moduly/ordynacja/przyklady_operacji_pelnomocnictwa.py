"""Przykłady operacji pełnomocnictw dla wspólnego testu wejść. Dane są fikcyjne.

Odmowy szukają pełnomocnictwa, którego nie ma, zakończonego już wpisu albo ogólnego na papierze bez awarii.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja import usluga_pelnomocnictwo as usluga
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import (
    DodajPelnomocnictwo,
    ListaPelnomocnictw,
    Pelnomocnictwo,
    PostacPelnomocnictwa,
    RodzajPelnomocnictwa,
    WycofanyWpis,
    ZakonczPelnomocnictwo,
    Zakonczenie,
)
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Dodanie i odmowy tworzą wpis albo szukają wpisu, którego nie ma."""


def _dodaj_czynne(k: Kontekst) -> None:
    """Jedno czynne pełnomocnictwo szczególne od 1.10.2026, numer 1."""
    usluga.dodaj_pelnomocnictwo(
        k,
        DodajPelnomocnictwo(
            rodzaj=RodzajPelnomocnictwa.SZCZEGOLNE,
            postac=PostacPelnomocnictwa.ELEKTRONICZNA,
            awaria_systemu=False,
            pelnomocnik="Jan Nowak",
            identyfikator=None,
            zawodowy=False,
            zakres="Deklaracje",
            wplynelo=date(2026, 10, 1),
            do=None,
            numer_crpo=None,
        ),
    )


def _dodaj_zakonczone(k: Kontekst) -> None:
    """Pełnomocnictwo już odwołane, więc drugie zakończenie ma być odmową."""
    _dodaj_czynne(k)
    usluga.zakoncz_pelnomocnictwo(
        k,
        ZakonczPelnomocnictwo(
            id=1,
            zakonczenie=Zakonczenie.ODWOLANIE,
            oswiadczono=date(2026, 10, 4),
            wplynelo=date(2026, 10, 5),
            zwolniony=False,
        ),
    )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwa",
        opis="Firma bez pełnomocnictw: lista na dzień 5.10.2026 jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-10-05"),),
        wynik=ListaPelnomocnictw(wiersze=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_dodaj",
        opis="Pełnomocnictwo szczególne elektroniczne od 1.10.2026: skutek od wpływu, bez końca.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "SZCZEGOLNE"),
            ("postac", "ELEKTRONICZNA"),
            ("awaria_systemu", "nie"),
            ("pelnomocnik", "Jan Nowak"),
            ("zawodowy", "nie"),
            ("zakres", "Deklaracje"),
            ("wplynelo", "2026-10-01"),
        ),
        wynik=Pelnomocnictwo(
            id=1,
            rodzaj=RodzajPelnomocnictwa.SZCZEGOLNE,
            pelnomocnik="Jan Nowak",
            zakres="Deklaracje",
            skutek_od=date(2026, 10, 1),
            skutek_do=None,
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_dodaj",
        opis="Ogólne na papierze bez awarii: odmowa, składa się elektronicznie.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "OGOLNE"),
            ("postac", "PAPIEROWA"),
            ("awaria_systemu", "nie"),
            ("pelnomocnik", "Jan Nowak"),
            ("zawodowy", "nie"),
            ("zakres", "Sprawy podatkowe"),
            ("wplynelo", "2026-10-05"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.ogolne_tylko_elektronicznie",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_dodaj",
        opis="Pełnomocnictwo KSeF: odmowa, uprawnienia nadaje KSeF.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "KSEF"),
            ("postac", "ELEKTRONICZNA"),
            ("awaria_systemu", "nie"),
            ("pelnomocnik", "Jan Nowak"),
            ("zawodowy", "nie"),
            ("zakres", "Faktury"),
            ("wplynelo", "2026-10-05"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.uprawnienia_ksef",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_zakoncz",
        opis="Odwołanie pełnomocnictwa numer 1: koniec we wpływie, bez dwóch tygodni.",
        przygotuj=_dodaj_czynne,
        teksty=(
            ("id", "1"),
            ("zakonczenie", "ODWOLANIE"),
            ("oswiadczono", "2026-10-04"),
            ("wplynelo", "2026-10-05"),
            ("zwolniony", "nie"),
        ),
        wynik=Pelnomocnictwo(
            id=1,
            rodzaj=RodzajPelnomocnictwa.SZCZEGOLNE,
            pelnomocnik="Jan Nowak",
            zakres="Deklaracje",
            skutek_od=date(2026, 10, 1),
            skutek_do=date(2026, 10, 5),
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_zakoncz",
        opis="Zakończenie pełnomocnictwa numer 1, które już jest odwołane: odmowa.",
        przygotuj=_dodaj_zakonczone,
        teksty=(
            ("id", "1"),
            ("zakonczenie", "ODWOLANIE"),
            ("oswiadczono", "2026-10-04"),
            ("wplynelo", "2026-10-05"),
            ("zwolniony", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.pelnomocnictwo_zakonczone",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_zakoncz",
        opis="Zakończenie pełnomocnictwa numer 999, którego nie ma: odmowa, nic się nie zapisuje.",
        przygotuj=_bez_stanu,
        teksty=(
            ("id", "999"),
            ("zakonczenie", "ODWOLANIE"),
            ("oswiadczono", "2026-10-04"),
            ("wplynelo", "2026-10-05"),
            ("zwolniony", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.pelnomocnictwo_nieznane",
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_wycofaj",
        opis="Wycofanie pomyłkowego wpisu numer 1 z powodem.",
        przygotuj=_dodaj_czynne,
        teksty=(("id", "1"), ("powod", "Wpisano dwa razy.")),
        wynik=WycofanyWpis(id=1),
    ),
    PrzykladOperacji(
        klucz="ordynacja.pelnomocnictwo_wycofaj",
        opis="Wycofanie wpisu numer 999, którego nie ma: odmowa, nic nie zostaje wycofane.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Wpisano dwa razy.")),
        wynik=None,
        kod_odmowy="ordynacja.pelnomocnictwo_nieznane",
    ),
)
