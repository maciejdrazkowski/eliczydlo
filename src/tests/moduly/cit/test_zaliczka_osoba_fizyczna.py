"""Zaliczka spółki nieruchomościowej od zbywcy będącego osobą fizyczną, art. 41 ust. 4f do 4i ustawy o PIT.

Wartości są przepisane z przykładów NI-01, NI-10, NI-11 i NI-12 w opisie kroku N09-2-17. Dane są fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_podatki_szczegolne import DaneZbyciaUdzialow, RodzajZbywcy, ZbycieUdzialow
from eliczydlo.moduly.cit.podstawy import CIT_26AA_1, PIT_41_4H
from eliczydlo.moduly.cit.reguly_podatki_szczegolne import (
    KLUCZ_USTALENIA_TERMINU,
    KOD_NIE_DOTYCZY,
    WYBOR_ZALICZKI,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


def _dane(
    rodzaj: RodzajZbywcy,
    *,
    zagraniczny: bool = True,
    dzien: date = date(2027, 1, 15),
) -> DaneZbyciaUdzialow:
    # Jak NI-01: udział 0,05, dochód 100 000 zł.
    transakcja = ZbycieUdzialow(dzien=dzien, udzial=Decimal("0.05"), dochod=Decimal("100000"), wartosc_rynkowa=None)
    return DaneZbyciaUdzialow(rodzaj_zbywcy=rodzaj, zbywca_zagraniczny=zagraniczny, transakcje=(transakcja,))


def _policz(dane: DaneZbyciaUdzialow) -> Obliczenie:
    return policz(WYBOR_ZALICZKI, dane, cechy=SPOLKA_CIT, na_dzien=dane.transakcje[-1].dzien, przepisy=PRZEPISY)


def test_ni_10_osoba_bez_miejsca_zamieszkania_liczy_zaliczke_z_pit():
    obliczenie = _policz(_dane(RodzajZbywcy.OSOBA_FIZYCZNA))
    assert obliczenie.kwota("podatek").wartosc == Decimal("19000")
    assert obliczenie.termin(KLUCZ_USTALENIA_TERMINU).dzien == date(2027, 2, 22)
    assert obliczenie.kwota("podstawa").przepisy == (PIT_41_4H,)


def test_ni_11_osoba_z_miejscem_zamieszkania_w_polsce_nie_dotyczy():
    with pytest.raises(Odmowa) as blad:
        _policz(_dane(RodzajZbywcy.OSOBA_FIZYCZNA, zagraniczny=False))
    assert blad.value.kod == KOD_NIE_DOTYCZY


def test_ni_12_transakcja_przed_1_kwietnia_2026_odmawia_braku_reguly():
    # Data sprzed początku reguły zaliczki (18.03.2026) to odmowa braku reguły, bez zgadywania wartości.
    with pytest.raises(Odmowa) as blad:
        _policz(_dane(RodzajZbywcy.OSOBA_FIZYCZNA, dzien=date(2026, 2, 16)))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_od_1_kwietnia_2026_osoba_fizyczna_dostaje_zaliczke():
    obliczenie = _policz(_dane(RodzajZbywcy.OSOBA_FIZYCZNA, dzien=date(2026, 4, 1)))
    assert obliczenie.kwota("podatek").wartosc == Decimal("19000")


def test_dzien_przed_1_kwietnia_2026_odmawia_mimo_progu():
    with pytest.raises(Odmowa) as blad:
        _policz(_dane(RodzajZbywcy.OSOBA_FIZYCZNA, dzien=date(2026, 3, 31)))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_podmiot_liczy_zaliczke_z_cit_art_26aa():
    obliczenie = _policz(_dane(RodzajZbywcy.PODMIOT))
    assert obliczenie.kwota("podatek").wartosc == Decimal("19000")
    assert obliczenie.kwota("podstawa").przepisy == (CIT_26AA_1,)
