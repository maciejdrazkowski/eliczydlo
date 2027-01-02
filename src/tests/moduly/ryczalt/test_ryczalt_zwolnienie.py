"""Zwolnienie przychodów ryczałtu (N02-2-3): przykłady W1 do W14 z opisu kroku.

Oczekiwane kwoty są przepisane z tabeli przykładów, a nie z kodu. Dzień liczenia to koniec okresu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu
from eliczydlo.moduly.ryczalt.dane_zwolnienie import DaneZwolnienia
from eliczydlo.moduly.ryczalt.reguly_zwolnienie import ZWOLNIENIE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
WSPOLNIK_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
STYCZ_2026 = Okres(date(2026, 1, 1), date(2026, 1, 31))
CZERW_2026 = Okres(date(2026, 6, 1), date(2026, 6, 30))
LIP_2026 = Okres(date(2026, 7, 1), date(2026, 7, 31))
SIERP_2026 = Okres(date(2026, 8, 1), date(2026, 8, 31))

# Kody części z opisu: źródło i stawka razy 1000.
D_30 = ("D_30", ZrodloPrzychodu.DZIALALNOSC, "0.03")
D_85 = ("D_85", ZrodloPrzychodu.DZIALALNOSC, "0.085")
D_120 = ("D_120", ZrodloPrzychodu.DZIALALNOSC, "0.12")
D_170 = ("D_170", ZrodloPrzychodu.DZIALALNOSC, "0.17")
N_85 = ("N_85", ZrodloPrzychodu.NAJEM_PRYWATNY, "0.085")


def _czesc(czesc: tuple[str, ZrodloPrzychodu, str], przychod: str) -> CzescRyczaltu:
    kod, zrodlo, stawka = czesc
    return CzescRyczaltu(kod, zrodlo, Decimal(stawka), Decimal(przychod))


def _licz(
    okres: Okres,
    cechy: Cechy,
    czesci: tuple[CzescRyczaltu, ...],
    narastajaco: str,
    wczesniej: str,
    wagi: tuple[str, ...],
) -> Obliczenie:
    dane = DaneZwolnienia(
        okres=okres,
        czesci=czesci,
        zwolnione_narastajaco=Decimal(narastajaco),
        zwolnione_wczesniej=Decimal(wczesniej),
        wagi=tuple(Decimal(waga) for waga in wagi),
    )
    return policz(ZWOLNIENIE, dane, cechy=cechy, na_dzien=okres.do, przepisy=PRZEPISY)


# Przykłady W1 do W11: okres, cechy, części, narastająco, wcześniej, wagi i oczekiwane kwoty z przykładów.
@pytest.mark.parametrize(
    ("okres", "cechy", "czesci", "narastajaco", "wczesniej", "wagi", "zwolnione", "po_zwolnieniu"),
    [
        pytest.param(
            STYCZ_2026, JDG_RYCZALT, (_czesc(D_170, "85528"),), "85527.99", "0", ("85528",),
            "85527.99", {"D_170": "0.01"}, id="W1",
        ),
        pytest.param(
            ROK_2026, JDG_RYCZALT, (_czesc(D_170, "85528"),), "85528", "0", ("85528",),
            "85528", {"D_170": "0"}, id="W2",
        ),
        pytest.param(
            ROK_2026, JDG_RYCZALT, (_czesc(D_170, "85527.99"),), "85528", "0", ("85527.99",),
            "85527.99", {"D_170": "0"}, id="W3",
        ),
        pytest.param(
            STYCZ_2026, JDG_RYCZALT,
            (_czesc(D_30, "1000"), _czesc(D_170, "3000"), _czesc(N_85, "2000")),
            "2000", "0", ("1000", "3000", "0"),
            "2000", {"D_30": "500", "D_170": "1500", "N_85": "2000"}, id="W4",
        ),
        pytest.param(
            STYCZ_2026, JDG_RYCZALT, (_czesc(D_170, "1000"),), "0", "0", ("1000",),
            "0", {"D_170": "1000"}, id="W5",
        ),
        pytest.param(
            LIP_2026, JDG_RYCZALT, (_czesc(D_85, "9000"),), "14000", "6000", ("9000",),
            "8000", {"D_85": "1000"}, id="W6",
        ),
        pytest.param(
            CZERW_2026, JDG_RYCZALT, (_czesc(D_85, "10000"), _czesc(D_170, "2000")), "6000", "0", ("6000", "0"),
            "6000", {"D_85": "4000", "D_170": "2000"}, id="W7",
        ),
        pytest.param(
            ROK_2026, JDG_RYCZALT, (_czesc(D_85, "80000"),), "60000", "0", ("60000",),
            "60000", {"D_85": "20000"}, id="W8",
        ),
        pytest.param(
            ROK_2026, JDG_RYCZALT, (_czesc(D_30, "9000"), _czesc(D_170, "61000")), "70000", "0", ("9000", "61000"),
            "70000", {"D_30": "0", "D_170": "0"}, id="W9",
        ),
        pytest.param(
            SIERP_2026, JDG_RYCZALT, (_czesc(D_85, "100"),), "5000", "5400", ("100",),
            "0", {"D_85": "100"}, id="W10",
        ),
        pytest.param(
            ROK_2026, WSPOLNIK_RYCZALT, (_czesc(D_120, "100"),), "100", "0", ("100",),
            "100", {"D_120": "0"}, id="W11",
        ),
    ],
)
def test_zwolnienie_przyklady(
    okres: Okres,
    cechy: Cechy,
    czesci: tuple[CzescRyczaltu, ...],
    narastajaco: str,
    wczesniej: str,
    wagi: tuple[str, ...],
    zwolnione: str,
    po_zwolnieniu: dict[str, str],
) -> None:
    wynik = _licz(okres, cechy, czesci, narastajaco, wczesniej, wagi)
    assert wynik.kwota("zwolnione").wartosc == Decimal(zwolnione)
    for kod, zostaje in po_zwolnieniu.items():
        assert wynik.kwota(f"po_zwolnieniu.{kod}").wartosc == Decimal(zostaje)


def test_zwolnienie_dzieli_kwote_na_czesci_proporcjonalnie() -> None:
    # W4: 2 000 dzieli się na części działalności w wadze 1 000 i 3 000, najem z wagą zero nie dostaje nic.
    wynik = _licz(
        STYCZ_2026,
        JDG_RYCZALT,
        (_czesc(D_30, "1000"), _czesc(D_170, "3000"), _czesc(N_85, "2000")),
        "2000",
        "0",
        ("1000", "3000", "0"),
    )
    assert wynik.kwota("zwolnione.D_30").wartosc == Decimal("500")
    assert wynik.kwota("zwolnione.D_170").wartosc == Decimal("1500")
    assert wynik.kwota("zwolnione.N_85").wartosc == Decimal("0")


# Przykład W12 do W14: formy firmy, w których ryczałt nie liczy zwolnienia.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_KPIR_SKALA, "ryczalt.inna_forma", id="W12"),
        pytest.param(SPOLKA_CYWILNA_KPIR, "ryczalt.u_wspolnika", id="W13"),
        pytest.param(SPOLKA_ZOO, "ryczalt.spolka_zoo", id="W14"),
    ],
)
def test_zwolnienie_odmawia_dla_innej_formy(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(STYCZ_2026, cechy, (_czesc(D_170, "100"),), "100", "0", ("100",))
    assert blad.value.kod == kod


def test_zwolnienie_waga_wieksza_od_przychodu_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        _licz(STYCZ_2026, JDG_RYCZALT, (_czesc(D_170, "100"),), "100", "0", ("101",))


def test_zwolnienie_waga_najmu_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        _licz(STYCZ_2026, JDG_RYCZALT, (_czesc(N_85, "100"),), "100", "0", ("100",))
