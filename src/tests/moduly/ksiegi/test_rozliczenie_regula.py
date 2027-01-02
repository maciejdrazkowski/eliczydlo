"""Przykłady 11.1 do 11.8 z opisu reguły rozliczenia w czasie: każdy punkt ma osobny test z wartością z tabeli.

Wartości oczekiwane są przepisane z tabeli przykładów, a nie wyliczone reguła. Próg podaje się wprost, bo reguła
nie czyta polityki. Przypadek 11.7 z datami i polityką sprawdza test usługi.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ksiegi.dane_rozliczenie import DaneRaty
from eliczydlo.moduly.ksiegi.reguly_rozliczenie import WYBOR_RATA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

# Rozliczenie liczy się dla spółki z księgami rachunkowymi, a dzień to ostatni dzień miesiąca raty.
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
DZIEN = date(2026, 12, 31)


def _licz(kwota: str, miesiecy: int, numer_raty: int, prog: str, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    dane = DaneRaty(kwota=Decimal(kwota), miesiecy=miesiecy, numer_raty=numer_raty, prog=Decimal(prog))
    return policz(WYBOR_RATA, dane, cechy=cechy, na_dzien=DZIEN, przepisy=PRZEPISY)


def test_11_1_pierwsza_rata_z_zaokraglenia_do_grosza() -> None:
    # 1000,00 na 12 miesięcy, rata 1: 1000 / 12 = 83,3333…, czyli 83,33.
    obl = _licz("1000.00", 12, 1, "500.00")
    assert obl.kwota("rata").wartosc == Decimal("83.33")


def test_11_2_ostatnia_rata_dostaje_reszte() -> None:
    # Rata 12: 83,33 razy 12 to 999,96, reszta 1000 minus 999,96 to 0,04, więc 83,33 plus 0,04 to 83,37.
    obl = _licz("1000.00", 12, 12, "500.00")
    assert obl.kwota("rata").wartosc == Decimal("83.37")


def test_11_3_zaokraglenie_polowy_grosza_i_ujemna_reszta() -> None:
    # 100,01 na 2: 50,005 zaokrągla się od połowy do 50,01. Rata 2: 100,02, reszta minus 0,01, więc 50,00.
    pierwsza = _licz("100.01", 2, 1, "0.00")
    ostatnia = _licz("100.01", 2, 2, "0.00")
    assert pierwsza.kwota("rata").wartosc == Decimal("50.01")
    assert ostatnia.kwota("rata").wartosc == Decimal("50.00")


def test_11_4_kwota_rowna_progowi_jest_rozliczana() -> None:
    obl = _licz("500.00", 1, 1, "500.00")
    assert obl.ustalenie("ponizej_progu").wartosc is False


def test_11_5_kwota_ponizej_progu_jest_oznaczona() -> None:
    obl = _licz("499.99", 1, 1, "500.00")
    assert obl.ustalenie("ponizej_progu").wartosc is True


def test_11_6_jedna_rata_zachowuje_kwote() -> None:
    obl = _licz("500.01", 1, 1, "500.00")
    assert obl.kwota("rata").wartosc == Decimal("500.01")


def test_11_7_rata_z_progiem_dnia_dekretu() -> None:
    # Koszt 600, rata za styczeń 2027 jako druga z dwunastu: 600 / 12 = 50,00. Próg 500 bierze się z dnia dekretu.
    obl = _licz("600.00", 12, 2, "500.00")
    assert obl.kwota("rata").wartosc == Decimal("50.00")
    assert obl.ustalenie("ponizej_progu").wartosc is False


def test_11_8_firma_z_kpir_nie_ma_rozliczen_w_czasie() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("1000.00", 12, 1, "500.00", cechy=KPIR)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"
