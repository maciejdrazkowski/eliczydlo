"""Zdalne wiele dokumentów: powtórzony klucz w JSON to odmowa, a nie cichy wybór ostatniej wartości.

Ta sama kontrola co przy jednym dokumencie (`wejscie_danych.bez_powtorzen`), więc test sprawdza ją na liście.
"""

from __future__ import annotations

import pytest

from eliczydlo.operacje import zdalne
from eliczydlo.silnik.odmowa import Odmowa


def test_lista_dokumentow_bez_powtorzen_przechodzi_bez_zmian() -> None:
    assert zdalne._lista_dokumentow('[{"nazwa": "a"}, {"nazwa": "b"}]') == [{"nazwa": "a"}, {"nazwa": "b"}]


def test_powtorzony_klucz_w_dokumencie_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        zdalne._lista_dokumentow('[{"nazwa": "a", "nazwa": "b"}]')

    assert blad.value.pole == "nazwa"
    assert "podano dwa razy" in blad.value.komunikat


def test_powtorzony_klucz_zagniezdzony_w_dokumencie_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        zdalne._lista_dokumentow('[{"adres": {"kod": "1", "kod": "2"}}]')

    assert blad.value.pole == "kod"


def test_ten_sam_klucz_w_roznych_dokumentach_to_nie_powtorka() -> None:
    assert zdalne._lista_dokumentow('[{"nazwa": "a"}, {"nazwa": "a"}]') == [{"nazwa": "a"}, {"nazwa": "a"}]
