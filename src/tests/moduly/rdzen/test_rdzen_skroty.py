"""Operacja rdzen.skroty_ustaw: zapis w okno.toml i odczyt, z którego strona składa `Rama.skroty`."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen.dane import UstawSkroty, WynikSkrotow
from eliczydlo.moduly.rdzen.usluga import skroty_ustaw
from eliczydlo.silnik.kontekst import KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.rama import skroty_strony
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.silnik.przepisy_testowe import PrzepisyTestowe

CHWILA = datetime(2027, 1, 1, 9, 0, tzinfo=ZoneInfo("Europe/Warsaw"))


def _kontekst(katalog: Path) -> KontekstProgramu:
    return KontekstProgramu(
        katalog_danych=katalog,
        config=None,
        zegar=Zegar(staly=CHWILA),
        przepisy=PrzepisyTestowe(),
        wykonawca=Wykonawca(osoba="Test", wejscie=Wejscie.CLI),
        id_polecenia="a" * 32,
    )


def _ustawienia(katalog: Path) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "rejestr.sqlite",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=None,
        zegar=Zegar(staly=CHWILA),
    )


def test_wylaczenie_skrotow_daje_false_w_ramie(tmp_path: Path) -> None:
    assert skroty_ustaw(_kontekst(tmp_path), UstawSkroty(wlaczone=False)) == WynikSkrotow(wlaczone=False)
    assert skroty_strony(_ustawienia(tmp_path)) is False


def test_wlaczenie_po_wylaczeniu_daje_true_w_ramie(tmp_path: Path) -> None:
    k = _kontekst(tmp_path)
    skroty_ustaw(k, UstawSkroty(wlaczone=False))
    assert skroty_ustaw(k, UstawSkroty(wlaczone=True)) == WynikSkrotow(wlaczone=True)
    assert skroty_strony(_ustawienia(tmp_path)) is True


def test_brak_pliku_okna_daje_wlaczone_skroty_w_ramie(tmp_path: Path) -> None:
    assert skroty_strony(_ustawienia(tmp_path)) is True


def test_uszkodzony_plik_okna_daje_odmowe_ze_sciezka_i_nic_nie_nadpisuje(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno\n", encoding="utf-8")
    with pytest.raises(Odmowa) as blad:
        skroty_ustaw(_kontekst(tmp_path), UstawSkroty(wlaczone=False))
    assert blad.value.kod == "rdzen.skroty_zapis"
    assert str(plik) in blad.value.komunikat
    assert plik.read_text(encoding="utf-8") == "[okno\n"
