"""Moment obowiązku podatkowego i adnotacje na fakturze. Oczekiwane wartości są z tabel przykładów N04-1-6.

Rachunki są zapisane ręcznie z przykładów, nie z funkcji. Przy budowlanej termin liczy program z przepisów, razem
z przesunięciem na dzień roboczy.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.vat.dane import DaneAdnotacji, DaneMomentu, PodstawaZwolnienia, RodzajSprzedazy
from eliczydlo.moduly.vat.usluga import adnotacje, moment
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import kontekst_testowy

PRZEPISY = wczytaj()
OGOLNA = RodzajSprzedazy.OGOLNA
BUDOWLANA = RodzajSprzedazy.BUDOWLANA_DLA_PODATNIKA
INNY = RodzajSprzedazy.INNY_MOMENT


@pytest.fixture
def k() -> Iterator[Kontekst]:
    # Firma testowa jest zwolniona od 1.01.2026, a usługi momentu nie czytają bazy.
    conn = sqlite3.connect(":memory:")
    yield replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    conn.close()


def _dzien(obliczenie: Obliczenie) -> date:
    wartosc = obliczenie.ustalenie("dzien_obowiazku").wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _klucze(obliczenie: Obliczenie) -> set[str]:
    return {ustalenie.klucz for ustalenie in obliczenie.ustalenia}


# Moment obowiązku (art. 19a ust. 1, 5, 7 i 8 ustawy o VAT).


def test_moment_001_ogolna_liczy_sie_z_dnia_wykonania_nie_z_faktury(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(OGOLNA, date(2027, 6, 14), date(2027, 7, 1), None, None))
    assert _dzien(obliczenie) == date(2027, 6, 14)
    assert obliczenie.regula == "vat.moment_obowiazku:moment_obowiazku"


def test_moment_002_budowlana_faktura_w_terminie_wyznacza_dzien(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(BUDOWLANA, date(2027, 4, 1), date(2027, 4, 30), None, None))
    assert _dzien(obliczenie) == date(2027, 4, 30)


def test_moment_003_budowlana_faktura_rowno_z_terminem_wyznacza_dzien(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(BUDOWLANA, date(2027, 4, 1), date(2027, 5, 1), None, None))
    assert _dzien(obliczenie) == date(2027, 5, 1)


# 1.05.2027 to sobota, 2.05 niedziela, a 3.05 święto, więc termin budowlanej przechodzi na 4.05.2027.
# Faktura z 2.05 mieści się w przesuniętym terminie, więc wyznacza dzień obowiązku.
def test_moment_004_budowlana_faktura_w_przesunietym_terminie_wyznacza_dzien(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(BUDOWLANA, date(2027, 4, 1), date(2027, 5, 2), None, None))
    assert _dzien(obliczenie) == date(2027, 5, 2)


def test_moment_004b_budowlana_faktura_z_5_05_po_terminie_daje_4_05(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(BUDOWLANA, date(2027, 4, 1), date(2027, 5, 5), None, None))
    assert _dzien(obliczenie) == date(2027, 5, 4)


def test_moment_005_budowlana_bez_faktury_daje_dzien_terminu(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(BUDOWLANA, date(2027, 4, 1), None, None, None))
    assert _dzien(obliczenie) == date(2027, 5, 4)


def test_moment_006_zaliczka_przed_wykonaniem_daje_kwote_i_reszte(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(OGOLNA, date(2027, 6, 14), None, Decimal("500.00"), date(2027, 3, 10)))
    assert _dzien(obliczenie) == date(2027, 3, 10)
    assert obliczenie.kwota("kwota_obowiazku").wartosc == Decimal("500.00")
    assert obliczenie.ustalenie("zostaje_reszta").wartosc is True


def test_moment_007_zaliczka_bez_wykonania_nie_ustala_reszty(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(OGOLNA, None, None, Decimal("500.00"), date(2027, 3, 10)))
    assert _dzien(obliczenie) == date(2027, 3, 10)
    assert obliczenie.kwota("kwota_obowiazku").wartosc == Decimal("500.00")
    assert "zostaje_reszta" not in _klucze(obliczenie)


def test_moment_008_zaplata_w_dniu_wykonania_nie_jest_zaliczka(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(OGOLNA, date(2027, 6, 14), None, Decimal("500.00"), date(2027, 6, 14)))
    assert _dzien(obliczenie) == date(2027, 6, 14)
    assert "kwota_obowiazku" not in obliczenie.wyniki


def test_moment_009_zwolniony_ogolna_z_dnia_poczatku_2026(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(OGOLNA, date(2026, 1, 2), None, None, None))
    assert _dzien(obliczenie) == date(2026, 1, 2)


def test_moment_010_ogolna_bez_wykonania_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        moment(k, DaneMomentu(OGOLNA, None, None, None, None))
    assert blad.value.kod == "vat.brak_dnia_wykonania"
    assert blad.value.pole == "wykonanie"


def test_moment_011_inny_moment_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        moment(k, DaneMomentu(INNY, date(2027, 6, 14), None, None, None))
    assert blad.value.kod == "vat.moment_nieobslugiwany"
    assert blad.value.pole == "rodzaj"


def test_moment_012_reszta_po_zaliczce_liczy_sie_z_wykonania(k: Kontekst) -> None:
    obliczenie = moment(k, DaneMomentu(OGOLNA, date(2027, 6, 14), None, None, None))
    assert _dzien(obliczenie) == date(2027, 6, 14)
    assert "zostaje_reszta" not in _klucze(obliczenie)


# Adnotacje na fakturze (art. 106e ust. 1 pkt 16, 19 lit. a i 27 ustawy o VAT).


def _adnotacje(k: Kontekst, polecenie: DaneAdnotacji) -> Obliczenie:
    return adnotacje(k, polecenie, date(2027, 6, 14))


def test_adnotacje_001_zwolnienie_art_113_daje_podstawe(k: Kontekst) -> None:
    obliczenie = _adnotacje(k, DaneAdnotacji(False, PodstawaZwolnienia.ART_113, None, False, None))
    assert obliczenie.ustalenie("sa_adnotacje").wartosc is True
    assert obliczenie.ustalenie("podstawa_zwolnienia").wartosc == "art. 113 ust. 1 i 9 ustawy o VAT"
    assert obliczenie.regula == "vat.adnotacje_faktury:adnotacje_faktury"


def test_adnotacje_002_metoda_kasowa_daje_napis(k: Kontekst) -> None:
    obliczenie = _adnotacje(k, DaneAdnotacji(True, None, None, False, None))
    assert obliczenie.ustalenie("sa_adnotacje").wartosc is True
    assert obliczenie.ustalenie("metoda_kasowa").wartosc == "metoda kasowa"


def test_adnotacje_003_nabywca_z_numerem_ex_daje_numer(k: Kontekst) -> None:
    obliczenie = _adnotacje(k, DaneAdnotacji(False, None, None, True, "FR123EX"))
    assert obliczenie.ustalenie("sa_adnotacje").wartosc is True
    assert obliczenie.ustalenie("numer_ex_nabywcy").wartosc == "FR123EX"


def test_adnotacje_004_bez_okolicznosci_adnotacji_nie_ma(k: Kontekst) -> None:
    obliczenie = _adnotacje(k, DaneAdnotacji(False, None, None, False, None))
    assert obliczenie.ustalenie("sa_adnotacje").wartosc is False
    assert _klucze(obliczenie) == {"sa_adnotacje"}


def test_adnotacje_005_zwolnienie_art_43_daje_przepis(k: Kontekst) -> None:
    przepis = "art. 43 ust. 1 pkt 19 ustawy o VAT"
    obliczenie = _adnotacje(k, DaneAdnotacji(False, PodstawaZwolnienia.ART_43, przepis, False, None))
    assert obliczenie.ustalenie("podstawa_zwolnienia").wartosc == przepis


def test_adnotacje_006_rozporzadzenie_daje_przepis(k: Kontekst) -> None:
    przepis = "§ 3 ust. 1 pkt 2 rozporządzenia"
    obliczenie = _adnotacje(k, DaneAdnotacji(False, PodstawaZwolnienia.ROZPORZADZENIE, przepis, False, None))
    assert obliczenie.ustalenie("podstawa_zwolnienia").wartosc == przepis


def test_adnotacje_007_zwolnienie_art_43_bez_przepisu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _adnotacje(k, DaneAdnotacji(False, PodstawaZwolnienia.ART_43, None, False, None))
    assert blad.value.kod == "vat.brak_podstawy_zwolnienia"
    assert blad.value.pole == "przepis"


def test_adnotacje_008_nabywca_ex_bez_numeru_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _adnotacje(k, DaneAdnotacji(False, None, None, True, None))
    assert blad.value.kod == "vat.brak_numeru_ex"
    assert blad.value.pole == "numer_ex"
