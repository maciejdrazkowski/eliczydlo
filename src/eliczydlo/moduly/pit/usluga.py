"""Usługi modułu PIT dla innych modułów i operacji. Każda leży w pliku swojego tematu, tutaj jest tylko eksport."""

from __future__ import annotations

from eliczydlo.moduly.pit.usluga_informacje import (
    dodaj_informacje,
    informacje_roku,
    nazwa_zrodla,
    wycofaj_informacje,
    zestawienie_informacji,
)
from datetime import date

from eliczydlo.moduly.pit.usluga_kwartalne import termin_platnosci_zaliczki
from eliczydlo.moduly.pit.usluga_kasowa import metoda_kasowa, zapisz_metode_kasowa
from eliczydlo.moduly.pit.usluga_waluty import przeliczenie_waluty, roznica_kursowa
from eliczydlo.moduly.pit.usluga_zagranica_opp import abolicyjna_roku, kwota_opp
from eliczydlo.moduly.pit.usluga_zeznanie_termin import termin_platnosci_zeznania
from eliczydlo.moduly.pit.usluga_ulgi_historia import zobowiazania_ulg
from eliczydlo.moduly.pit.usluga_ulgi_rozliczenie import (
    cofnij_rozliczenie_ulg,
    czesci_doliczen,
    policz_doliczenia,
    policz_ulge,
    zapisz_rozliczenie_ulg,
)
from eliczydlo.moduly.pit.usluga_inwestycje_utrata import (
    cofnij_utrate,
    dostepnosc_inwestycji,
    podatek_po_utracie,
    podglad_utraty,
    zapisz_utrate,
    zapisz_wplate_utraty,
    zobowiazania_inwestycji,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia

__all__ = [
    "abolicyjna_roku",
    "dodaj_informacje",
    "informacje_roku",
    "kwota_opp",
    "metoda_kasowa",
    "nazwa_zrodla",
    "przeliczenie_waluty",
    "roznica_kursowa",
    "termin_platnosci",
    "wycofaj_informacje",
    "zapisz_metode_kasowa",
    "zestawienie_informacji",
    "cofnij_utrate",
    "dostepnosc_inwestycji",
    "podatek_po_utracie",
    "podglad_utraty",
    "zapisz_utrate",
    "zapisz_wplate_utraty",
    "zobowiazania_inwestycji",
    "cofnij_rozliczenie_ulg",
    "czesci_doliczen",
    "policz_doliczenia",
    "policz_ulge",
    "zapisz_rozliczenie_ulg",
    "zobowiazania_ulg",
]


def termin_platnosci(k: Kontekst, podatek: PodatekPrzedawnienia, okres: Okres) -> date | None:
    # Zaliczki i roczny PIT mają każdy swój termin, a inne podatki z tej usługi terminu nie dostają.
    if podatek is PodatekPrzedawnienia.ZALICZKA_PIT:
        return termin_platnosci_zaliczki(k, okres)
    if podatek is PodatekPrzedawnienia.ROCZNY_PIT:
        return termin_platnosci_zeznania(k, okres)
    return None
