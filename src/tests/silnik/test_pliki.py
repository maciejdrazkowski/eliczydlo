"""Plik załączony do wyniku: pola z kontraktu i niezmienność."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, fields

import pytest

from eliczydlo.silnik.pliki import Plik


def test_plik_ma_pola_z_kontraktu_i_nie_da_sie_go_zmienic():
    assert [pole.name for pole in fields(Plik)] == ["nazwa", "typ_mime", "tresc"]
    plik = Plik("wyciag.txt", "text/plain", b"dane")
    pole = "nazwa"
    with pytest.raises(FrozenInstanceError):
        setattr(plik, pole, "inna")
