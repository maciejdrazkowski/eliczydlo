"""Operacje reszt ulg: klucze, menu odczytu i cofnięcie wpisu reszty."""

from __future__ import annotations

from eliczydlo.moduly.pit.operacje_ulgi import OPERACJE_ULGI
from eliczydlo.operacje.deklaracja import Menu


def test_klucze_operacji_ulg() -> None:
    assert {operacja.klucz for operacja in OPERACJE_ULGI} == {
        "pit.ulgi_reszty",
        "pit.ulga_reszta_wpisz",
        "pit.ulga_reszta_cofnij",
    }


def test_odczyt_reszt_jest_w_menu_podatki() -> None:
    odczyt = next(operacja for operacja in OPERACJE_ULGI if operacja.klucz == "pit.ulgi_reszty")
    assert odczyt.menu == Menu("Podatki", 61)


def test_wpis_reszty_cofa_sie_przez_cofnij() -> None:
    wpis = next(operacja for operacja in OPERACJE_ULGI if operacja.klucz == "pit.ulga_reszta_wpisz")
    cofa = wpis.cofa_operacja
    assert cofa is not None
    assert cofa.operacja == "pit.ulga_reszta_cofnij"
    assert cofa.pole_polecenia == "ulga_kwota_id"
    assert cofa.pole_wyniku == "id"
