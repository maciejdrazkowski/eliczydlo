"""Zeznanie PIT-36 na skali: przykłady 6-01 do 6-11 i odmowa ulgi na dzieci ponad podatek."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.reguly_zeznanie_skala import ZEZNANIE_SKALA, DaneZeznaniaSkali
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Kwota, Obliczenie

DZIEN = date(2026, 12, 31)
ZERO = Decimal(0)

JDG_SKALA = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _kwota(klucz: str, nazwa: str, wartosc: Decimal) -> Kwota:
    return Kwota(klucz, nazwa, wartosc, Jednostka.ZL, "test", (), (), None)


def _podstawa(podatek: str, dochod: str = "0", strata_do: str = "0") -> Obliczenie:
    # Podstawa zeznania na skali w kształcie, jaki czyta reguła: tylko te trzy kwoty.
    kwoty = (
        _kwota("podatek", "Podatek", Decimal(podatek)),
        _kwota("dochod/dzialalnosc", "Dochód z działalności", Decimal(dochod)),
        _kwota("strata_do_odliczenia", "Strata do odliczenia w kolejnych latach", Decimal(strata_do)),
    )
    return Obliczenie(regula="pit.zeznanie_skala_podstawa", dzien=DZIEN, kwoty=kwoty, ustalenia=(), wyniki=())


def _dane(podatek: str, **zmiany: Decimal) -> DaneZeznaniaSkali:
    dane = DaneZeznaniaSkali(
        podstawa=_podstawa(podatek),
        ulga_abolicyjna=ZERO,
        ip_podatek_do_odliczenia=ZERO,
        dzieci_odliczenie=ZERO,
        dzieci_zwrot=ZERO,
        podatek_ip=ZERO,
        br_do_oddania=ZERO,
        br_zwrot=ZERO,
        zaliczki_nalezne=ZERO,
        zaliczki_wplacone=ZERO,
        podatek_po_utracie=ZERO,
        utrata_z_wlasnym_terminem=ZERO,
    )
    return replace(dane, **zmiany)


def _licz(przepisy: Przepisy, dane: DaneZeznaniaSkali) -> Obliczenie:
    return policz(ZEZNANIE_SKALA, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=przepisy)


# Każdy wiersz: podatek z podstawy, zmiany w danych, oczekiwane kwoty wyniku z opisu przykładu.
PRZYKLADY = [
    pytest.param(
        "2252.88",
        {"dzieci_odliczenie": Decimal("1112.04"), "zaliczki_wplacone": Decimal("3000")},
        {"podatek_nalezny": "1141", "nadplata": "1859", "do_zaplaty": "0"},
        id="6-01",
    ),
    pytest.param(
        "500",
        {"dzieci_odliczenie": Decimal("500"), "dzieci_zwrot": Decimal("612.04")},
        {"podatek_nalezny": "0", "do_zaplaty": "0", "zwrot_laczny": "612.04"},
        id="6-02",
    ),
    pytest.param(
        "500",
        {
            "dzieci_odliczenie": Decimal("500"),
            "dzieci_zwrot": Decimal("612.04"),
            "podatek_ip": Decimal("1000"),
        },
        {"do_zaplaty": "1000", "do_zaplaty_po_zwrocie": "387.96", "zwrot_laczny": "0"},
        id="6-03",
    ),
    pytest.param(
        "8400",
        {"ulga_abolicyjna": Decimal("1360"), "zaliczki_wplacone": Decimal("7000")},
        {"podatek_nalezny": "7040", "do_zaplaty": "40"},
        id="6-04",
    ),
    pytest.param(
        "8400.49",
        {},
        {"podatek_nalezny": "8400"},
        id="6-05",
    ),
    pytest.param(
        "8400.50",
        {},
        {"podatek_nalezny": "8401"},
        id="6-05b",
    ),
    pytest.param(
        "8400",
        {"zaliczki_wplacone": Decimal("8399")},
        {"do_zaplaty": "1", "nadplata": "0"},
        id="6-06",
    ),
    pytest.param(
        "8400",
        {"zaliczki_wplacone": Decimal("8400")},
        {"do_zaplaty": "0", "nadplata": "0"},
        id="6-06b",
    ),
    pytest.param(
        "8400",
        {"zaliczki_wplacone": Decimal("8401")},
        {"do_zaplaty": "0", "nadplata": "1"},
        id="6-06c",
    ),
    pytest.param(
        "8400",
        {"ip_podatek_do_odliczenia": Decimal("400"), "br_do_oddania": Decimal("100"), "br_zwrot": Decimal("200")},
        {"podatek_przed_dziecmi": "8000", "zobowiazanie": "8100", "do_zaplaty": "8100", "br_zwrot": "200"},
        id="6-08",
    ),
    pytest.param(
        "8400",
        {"zaliczki_wplacone": Decimal("8000")},
        {"do_zaplaty": "400"},
        id="6-09",
    ),
    pytest.param(
        "9999.96",
        {"zaliczki_wplacone": Decimal("9500")},
        {"podatek_nalezny": "10000", "do_zaplaty": "500"},
        id="6-11",
    ),
]


@pytest.mark.parametrize(("podatek", "zmiany", "oczekiwane"), PRZYKLADY)
def test_przyklady_skali(
    przepisy: Przepisy, podatek: str, zmiany: dict[str, Decimal], oczekiwane: dict[str, str]
) -> None:
    dane = _dane(podatek, **zmiany)
    obliczenie = _licz(przepisy, dane)
    for klucz, wartosc in oczekiwane.items():
        assert obliczenie.kwota(klucz).wartosc == Decimal(wartosc), klucz


def test_przyklad_6_07_dzieci_ponad_podatek(przepisy: Przepisy) -> None:
    dane = _dane("500", dzieci_odliczenie=Decimal("500.01"))
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, dane)
    assert blad.value.kod == "pit.dzieci_ponad_podatek"
    assert blad.value.pole == "dzieci_odliczenie"


@pytest.mark.parametrize(
    ("dochod", "oczekiwany"),
    [
        pytest.param("120000", "120000", id="6-10"),
        pytest.param("0", "0", id="6-10b"),
    ],
)
def test_przyklad_6_10_dochod_przechodzi_z_podstawy(przepisy: Przepisy, dochod: str, oczekiwany: str) -> None:
    dane = replace(_dane("8520"), podstawa=_podstawa("8520", dochod=dochod))
    obliczenie = _licz(przepisy, dane)
    assert obliczenie.kwota("dochod_dzialalnosci").wartosc == Decimal(oczekiwany)
