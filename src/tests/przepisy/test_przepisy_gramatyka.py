"""Zapis jednostki prawa wg `gramatyka.JEDNOSTKA` (kroki FC-2b i FC-2a).

Każdy zapis z opisu kroku ma osobny przypadek, a zapis odrzucony nie może przejść przez gramatykę.
"""

import pytest

from eliczydlo.przepisy.gramatyka import JEDNOSTKA, sprawdz_jednostke


@pytest.mark.parametrize(
    "zapis",
    [
        "art. 94(3a)",
        "art. 77(2)",
        "art. 87(1) § 1 pkt 1",
        "art. 270 pkt 2(1)",
        "zał. 1 poz. 14",
        "zał. 1 cz. IV",
    ],
)
def test_zapis_z_opisu_przechodzi_gramatyke(zapis: str) -> None:
    assert JEDNOSTKA.fullmatch(zapis) is not None


@pytest.mark.parametrize("zapis", ["zał. poz. 14", "art. 94(a)"])
def test_zapis_z_opisu_odrzucony_przez_gramatyke(zapis: str) -> None:
    assert JEDNOSTKA.fullmatch(zapis) is None
    with pytest.raises(ValueError, match="gramatyki"):
        sprawdz_jednostke("DU/1998/887", zapis)


@pytest.mark.parametrize(
    "zapis",
    [
        "art. 146ef ust. 1 pkt 1",
        "art. 1 pkt 1 lit. a tiret 2",
        "§ 1 ust. 2 pkt 3 lit. a",
        "pkt 14 lit. b",
        "poz. 14",
        "zał. 1",
        "art. 146ef",
        "art. 1 ust. 3za",
    ],
)
def test_zapis_numeru_z_litera_i_zalacznika(zapis: str) -> None:
    sprawdz_jednostke("DU/1991/350", zapis)


@pytest.mark.parametrize(
    "zapis",
    ["art 1", "art. 1 i 2", "art. 1-3", "par. 1", "zd. 2", "art. 94(3a", "art. 1  pkt 1", "§ 1 zał. 1 poz. 1"],
)
def test_zapis_spoza_gramatyki_jest_odrzucony(zapis: str) -> None:
    with pytest.raises(ValueError):
        sprawdz_jednostke("DU/1991/350", zapis)


def test_paragraf_bez_artykulu_przechodzi_gramatyke() -> None:
    # Rozporządzenie nie ma artykułów, więc jego jednostką bywa sam `§ 1`.
    assert JEDNOSTKA.fullmatch("§ 1") is not None
    sprawdz_jednostke("DU/2026/1213", "§ 1")


def test_punkt_bez_artykulu_przechodzi_gramatyke() -> None:
    # Obwieszczenie dzieli się na punkty, więc jednostką bywa sam `pkt 2`.
    assert JEDNOSTKA.fullmatch("pkt 2") is not None
    sprawdz_jednostke("DU/2026/1213", "pkt 2")


@pytest.mark.parametrize("zapis", ["§1", "pkt", "pkt 2 ust. 1", "ust. 2", "§ 1 pkt"])
def test_bledna_postac_aktu_bez_artykulow_odrzucona(zapis: str) -> None:
    assert JEDNOSTKA.fullmatch(zapis) is None
    with pytest.raises(ValueError, match="gramatyki"):
        sprawdz_jednostke("DU/2026/1213", zapis)
