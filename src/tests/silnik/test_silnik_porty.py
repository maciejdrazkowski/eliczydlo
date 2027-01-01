from pathlib import Path

import pytest

from eliczydlo.silnik.porty import CelKopii, Porty
from tests.atrapy.porty import atrapy_portow


def test_zabronione_przy_uzyciu_zglasza_blad_programu() -> None:
    porty = Porty.zabronione()
    with pytest.raises(ValueError, match="port `siec` użyty.*sieć jest zabroniona"):
        getattr(porty, "siec")


def test_zabronione_kopia_zdalna_zglasza_nazwe_portu() -> None:
    cel = CelKopii(nazwa="zdalny", sciezka="/nieistniejaca", szyfrowanie_wymagane=True)
    with pytest.raises(ValueError, match="port `kopia_zdalna` użyty"):
        Porty.zabronione().kopia_zdalna.wyslij_katalog(cel, Path("kopia"), "zdalny", limit_s=1)


def test_atrapa_bez_podmian_to_porty() -> None:
    assert isinstance(atrapy_portow(), Porty)


def test_atrapa_z_podmiana_nieistniejacego_portu_odmawia() -> None:
    with pytest.raises(TypeError):
        atrapy_portow(siec=object())
