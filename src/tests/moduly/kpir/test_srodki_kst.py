"""Symbol KŚT ewidencji środków trwałych (N03-3-1). Każdy punkt T-01 do T-06 z opisu kroku ma osobną funkcję.

Oczekiwane wartości są z opisu kroku, a nie z testowanej funkcji. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.kpir.dane_srodki_odpis import DaneSymbolu
from eliczydlo.moduly.kpir.reguly import KODY_ODMOW
from eliczydlo.moduly.kpir.reguly_srodki_kst import WYBOR_SYMBOL_KST
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
CECHY = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
DZIEN = date(2027, 1, 2)


def _policz(symbol: str, dzien: date = DZIEN) -> Obliczenie:
    return policz(WYBOR_SYMBOL_KST, DaneSymbolu(symbol), cechy=CECHY, na_dzien=dzien, przepisy=PRZEPISY)


def test_t01_symbol_4_to_szczebel_grupa_i_grupa_4() -> None:
    o = _policz("4")
    assert o.ustalenie("szczebel").wartosc == "grupa"
    assert o.ustalenie("grupa").wartosc == "4"


def test_t02_symbol_48_to_szczebel_podgrupa_i_grupa_4() -> None:
    o = _policz("48")
    assert o.ustalenie("szczebel").wartosc == "podgrupa"
    assert o.ustalenie("grupa").wartosc == "4"


def test_t03_symbol_487_to_szczebel_rodzaj_i_grupa_4() -> None:
    o = _policz("487")
    assert o.ustalenie("szczebel").wartosc == "rodzaj"
    assert o.ustalenie("grupa").wartosc == "4"


def test_t04_symbol_4870_to_odmowa_z_polem_symbol() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _policz("4870")
    assert wyjatek.value.kod == "kpir.symbol_kst_zly"
    assert wyjatek.value.pole == "symbol"


def test_t05_symbol_4A_to_ta_sama_odmowa() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _policz("4A")
    assert wyjatek.value.kod == "kpir.symbol_kst_zly"


def test_t06_symbol_0_od_1_stycznia_2017_to_grupa_0() -> None:
    o = _policz("0", date(2017, 1, 1))
    assert o.ustalenie("grupa").wartosc == "0"


def test_dzien_przed_poczatkiem_klasyfikacji_to_brak_reguly() -> None:
    with pytest.raises(Odmowa) as wyjatek:
        _policz("4", date(2016, 12, 31))
    assert wyjatek.value.kod == "przepisy.brak_reguly"


def test_kod_odmowy_symbolu_jest_w_liscie_kodow_modulu() -> None:
    assert "kpir.symbol_kst_zly" in KODY_ODMOW
