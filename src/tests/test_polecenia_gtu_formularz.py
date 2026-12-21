"""Pole GTU z okna kreatora: kody po przecinku, nieznany kod to odmowa przed rezerwacją numeru."""

from __future__ import annotations

import pytest

from eliczydlo.bledy import BladFormularzaFakturyError
from eliczydlo.klienci import polecenia


def test_kody_gtu_z_pola_daja_zbior_dwucyfrowy():
    assert polecenia.kody_gtu_z_formularza("1, 12") == frozenset({"01", "12"})


def test_puste_pole_to_brak_oznaczen_gtu():
    assert polecenia.kody_gtu_z_formularza("") == frozenset()


def test_nieznany_kod_gtu_to_odmowa_z_nazwa_kodu():
    with pytest.raises(BladFormularzaFakturyError, match="99"):
        polecenia.kody_gtu_z_formularza("12,99")
