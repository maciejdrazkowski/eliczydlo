"""Znaki w nazwie firmy: rejestr przyjmuje wszystko, co TOML przyjmuje, i odmawia przed zapisem reszty."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme, wczytaj_rejestr

NIP_TESTOWY = "1234563218"


def test_tabulator_w_nazwie_zapisuje_sie_w_rejestrze(tmp_path: Path) -> None:
    rejestr = tmp_path / "podmioty.toml"

    dopisz_firme(rejestr, WpisFirmy(id=NIP_TESTOWY, nazwa="Firma\tTestowa", config=tmp_path / "firma" / "config.toml"))

    (wpis,) = wczytaj_rejestr(rejestr)
    assert wpis.nazwa == "Firma\tTestowa"


def test_znak_sterujacy_w_nazwie_odmawia_przed_zapisem_rejestru(tmp_path: Path) -> None:
    rejestr = tmp_path / "podmioty.toml"

    with pytest.raises(Odmowa) as blad:
        dopisz_firme(rejestr, WpisFirmy(id=NIP_TESTOWY, nazwa="Firma\x01", config=tmp_path / "config.toml"))

    assert blad.value.kod == "strona.rejestr_zly_tekst"
    assert not rejestr.exists()
