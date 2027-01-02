"""Zobowiązania i termin płatności CIT: części listy zobowiązań i termin podatku rocznego.

Spółka, która nie liczy zwykłego CIT, dostaje pusty wynik, a nie odmowę. Odmowa zostaje tylko tam, gdzie
termin jest potrzebny do czegoś konkretnego, czyli w `termin_zeznania`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from eliczydlo.moduly.cit.podstawy import OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.usluga_budynki import zobowiazania_budynki
from eliczydlo.moduly.cit.usluga_cfc_podatek import zobowiazania_cfc
from eliczydlo.moduly.cit.usluga_podatki_szczegolne import zobowiazania_szczegolne
from eliczydlo.moduly.cit.usluga_exit import zobowiazania_exit
from eliczydlo.moduly.cit.reguly_zeznanie import WYBOR_ZEZNANIE
from eliczydlo.moduly.cit.usluga_rok import data_zlozenia_zeznania, termin_zeznania
from eliczydlo.moduly.cit.usluga_zaklady import zobowiazania_zaklady
from eliczydlo.moduly.cit.usluga_zrodlo import zobowiazania_zrodlo
from eliczydlo.moduly.cit.usluga_tpr import zobowiazania_tpr
from eliczydlo.moduly.cit.usluga_zrodlo_obowiazki import zobowiazania_zrodlo_obowiazki
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zobowiazanie import PodatekPrzedawnienia, Zobowiazanie


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    return tuple(pozycja for czesc in CZESCI_ZOBOWIAZAN for pozycja in czesc(k, okres))


def termin_platnosci(k: Kontekst, podatek: PodatekPrzedawnienia, okres: Okres) -> date | None:
    match podatek:
        case PodatekPrzedawnienia.ROCZNY_CIT:
            if not _podatnik_cit(k, okres):
                return None
            return termin_zeznania(k, okres).dzien
        case _:
            return None


def zobowiazania_zeznania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    if not _podatnik_cit(k, okres):
        return ()
    return (
        Zobowiazanie(
            klucz="cit.zeznanie",
            nazwa="Złożenie CIT-8",
            kwota=None,
            termin=termin_zeznania(k, okres),
            encja="zeznanie_cit",
            encja_id=f"{okres.do.year:04d}",
            zalatwiono=data_zlozenia_zeznania(k, okres),
        ),
    )


def _podatnik_cit(k: Kontekst, okres: Okres) -> bool:
    # Rok sprzed początku przepisów zostaje w starym programie, więc nie ma dla niego pozycji.
    if okres.do < OD_ROKU_PODATKOWEGO:
        return False
    try:
        cechy = k.firma.na_dzien(okres.do)
    except Odmowa as blad:
        # Firma bez cech tego dnia jeszcze nie istniała, więc nie ma zobowiązania CIT za ten rok.
        if blad.kod != "firma.brak_cech":
            raise
        return False
    return WYBOR_ZEZNANIE.dostepnosc(cechy, okres.do).stan is Stan.LICZY


# Każda część listy zobowiązań CIT dopisuje się tutaj, a `zobowiazania` składa je w jedną listę.
CZESCI_ZOBOWIAZAN: tuple[Callable[[Kontekst, Okres], tuple[Zobowiazanie, ...]], ...] = (
    zobowiazania_zeznania,
    zobowiazania_budynki,
    zobowiazania_exit,
    zobowiazania_zrodlo,
    zobowiazania_zrodlo_obowiazki,
    zobowiazania_zaklady,
    zobowiazania_cfc,
    zobowiazania_szczegolne,
    zobowiazania_tpr,
)
