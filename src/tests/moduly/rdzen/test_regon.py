"""Numer REGON: długość z przepisów, znaki, zgodność jednostki lokalnej z numerem podmiotu i dzień przed początkiem."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.rdzen.dane_regon import DaneNumeruRegon, RodzajRegon
from eliczydlo.moduly.rdzen.reguly_regon import NUMER_REGON
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
PODMIOT = "123456785"
DZIEN = date(2026, 12, 16)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _policz(
    przepisy: ZbiorPrzepisow,
    numer: str,
    rodzaj: RodzajRegon = RodzajRegon.PODMIOT,
    regon_podmiotu: str | None = None,
    dzien: date = DZIEN,
) -> Obliczenie:
    dane = DaneNumeruRegon(numer=numer, rodzaj=rodzaj, regon_podmiotu=regon_podmiotu)
    return policz(NUMER_REGON, dane, cechy=JDG, na_dzien=dzien, przepisy=przepisy)


@pytest.mark.parametrize(
    ("numer", "rodzaj", "regon_podmiotu"),
    [
        (PODMIOT, RodzajRegon.PODMIOT, None),
        ("12345678500012", RodzajRegon.JEDNOSTKA_LOKALNA, PODMIOT),
        ("12345678500012", RodzajRegon.JEDNOSTKA_LOKALNA, None),
    ],
)
def test_poprawna_dlugosc_przechodzi_i_mowi_o_cyfrze_kontrolnej(
    przepisy: ZbiorPrzepisow, numer: str, rodzaj: RodzajRegon, regon_podmiotu: str | None
) -> None:
    obliczenie = _policz(przepisy, numer, rodzaj, regon_podmiotu)
    ustalenie = obliczenie.ustalenie("cyfra_kontrolna")
    assert ustalenie.wartosc == "nie sprawdzono"


@pytest.mark.parametrize(
    ("numer", "rodzaj"),
    [
        ("12345678", RodzajRegon.PODMIOT),
        ("1234567850", RodzajRegon.PODMIOT),
        ("1234567850001", RodzajRegon.JEDNOSTKA_LOKALNA),
        ("123456785000123", RodzajRegon.JEDNOSTKA_LOKALNA),
    ],
)
def test_zla_dlugosc_odmawia_z_kodem_dlugosci(przepisy: ZbiorPrzepisow, numer: str, rodzaj: RodzajRegon) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, numer, rodzaj)
    assert blad.value.kod == "rdzen.regon_dlugosc"
    assert blad.value.pole == "numer"


def test_litera_w_numerze_odmawia_znakami(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, "12345678A")
    assert blad.value.kod == "rdzen.regon_znaki"


def test_jednostka_z_innymi_dziewiecioma_cyframi_odmawia(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, "98765432100012", RodzajRegon.JEDNOSTKA_LOKALNA, PODMIOT)
    assert blad.value.kod == "rdzen.regon_inny_podmiot"


def test_dzien_przed_poczatkiem_przepisow_daje_brak_reguly(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, PODMIOT, dzien=date(2015, 11, 30))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_podmiot_od_pierwszego_dnia_okna(przepisy: ZbiorPrzepisow) -> None:
    obliczenie = _policz(przepisy, PODMIOT, dzien=date(2015, 12, 1))
    assert obliczenie.ustalenie("cyfra_kontrolna").wartosc == "nie sprawdzono"
