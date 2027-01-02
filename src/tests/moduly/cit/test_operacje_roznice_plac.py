"""Operacja `cit.roznice_plac_zapisz`: zapis z podglądem i potwierdzeniem, zgodnie z krokiem N09-2-12."""

from __future__ import annotations

from eliczydlo.moduly.cit.dane_roznice_plac import PropozycjaRoznicPlac
from eliczydlo.moduly.cit.operacje import OPERACJE
from eliczydlo.moduly.cit.operacje_roznice_plac import OPERACJE_ROZNICE_PLAC
from eliczydlo.operacje.deklaracja import Skutek


def test_operacja_zapisu_ma_podglad_i_przycisk() -> None:
    (operacja,) = OPERACJE_ROZNICE_PLAC
    assert operacja.klucz == "cit.roznice_plac_zapisz"
    assert operacja.skutek is Skutek.ZAPIS
    assert operacja.polecenie is PropozycjaRoznicPlac
    assert operacja.potwierdzenie is not None
    assert operacja.potwierdzenie.przycisk == "Zapisz różnice"


def test_operacja_cofniecia_opisana_zgodnie_z_krokiem() -> None:
    (operacja,) = OPERACJE_ROZNICE_PLAC
    assert operacja.cofniecie == "Cofnij wiersze na liście różnic."


def test_operacja_jest_w_rejestrze_modulu() -> None:
    assert any(operacja.klucz == "cit.roznice_plac_zapisz" for operacja in OPERACJE)
