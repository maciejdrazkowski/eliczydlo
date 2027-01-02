"""Usługa ulgi abolicyjnej i 1,5 % na OPP: liczy kwoty z podanych podatków. Nic nie zapisuje, nie woła zeznania."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_zagranica_opp import DaneAbolicji, DaneOpp, PytanieAbolicji, PytanieOpp
from eliczydlo.moduly.pit.dostepnosc import dostepnosc_osoby
from eliczydlo.moduly.pit.reguly_zagranica_opp import PRZEKAZANIE_OPP, ULGA_ABOLICYJNA
from eliczydlo.moduly.pit.usluga_zeznanie_termin import dzien_cech
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc


def abolicyjna_roku(k: Kontekst, p: PytanieAbolicji) -> Obliczenie:
    # Ulgę liczy się na ostatni dzień roku, bo do tego dnia obowiązują przepisy roku podatkowego.
    dzien = date(p.rok, 12, 31)
    dane = DaneAbolicji(
        podatek_proporcjonalny=p.podatek_proporcjonalny,
        podatek_z_wylaczeniem=p.podatek_z_wylaczeniem,
        zrodlo_objete=p.odpowiedzi.zrodlo_objete,
        kraj_wylaczony=p.odpowiedzi.kraj_wylaczony,
        praca_poza_ladem=p.odpowiedzi.praca_poza_ladem,
    )
    return policz(
        ULGA_ABOLICYJNA,
        dane,
        cechy=_cechy(k, p.wspolnik_id, dzien_cech(k, p.wspolnik_id, p.rok)),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def kwota_opp(k: Kontekst, p: PytanieOpp) -> Obliczenie:
    dzien = date(p.rok, 12, 31)
    dane = DaneOpp(podatek_nalezny=p.podatek_nalezny, krs=p.krs, wskazana_kwota=p.wskazana_kwota)
    return policz(
        PRZEKAZANIE_OPP,
        dane,
        cechy=_cechy(k, p.wspolnik_id, dzien_cech(k, p.wspolnik_id, p.rok)),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def dostepnosc_abolicji(k: Kontekst, dzien: date) -> Dostepnosc:
    # Dostępność liczy ta sama tabela co wynik, więc ekran nie pokaże operacji, której program nie policzy.
    return dostepnosc_osoby(ULGA_ABOLICYJNA, k.firma.na_dzien(dzien), dzien)


def dostepnosc_opp(k: Kontekst, dzien: date) -> Dostepnosc:
    return dostepnosc_osoby(PRZEKAZANIE_OPP, k.firma.na_dzien(dzien), dzien)


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    # Podatek liczy się od dochodu firmy albo od udziału wspólnika, więc cechy bierze się z tego, kogo pytamy.
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)
