"""Podział raty decyzji organu: należność raty i część należności zapłaconą. Wartości z przykładów N11-1-5, nie z kodu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_decyzja import DanePodzialuRaty
from eliczydlo.moduly.ordynacja.reguly_decyzja import PODZIAL_RATY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.licz import policz
from tests.atrapy.kontekst import firma_testowa

PRZEPISY = wczytaj()
DZIEN = date(2026, 4, 30)


def _podzial(kwota: str, w_tym: str, zaplacono: str) -> tuple[Decimal, Decimal]:
    cechy = firma_testowa().okresy[0].cechy
    dane = DanePodzialuRaty(kwota=Decimal(kwota), w_tym_odsetki=Decimal(w_tym), zaplacono=Decimal(zaplacono))
    ob = policz(PODZIAL_RATY, dane, cechy=cechy, na_dzien=DZIEN, przepisy=PRZEPISY)
    return ob.kwota("naleznosc_raty").wartosc, ob.kwota("naleznosc_zaplacona").wartosc


@pytest.mark.parametrize(
    ("zaplacono", "oczekiwana"),
    [
        # 5-01: bez wpłat należność raty 5 000 i zero zapłacone.
        ("0", "0"),
        # 5-02: 2 625 × 5 000 / 5 250 = 2 500.
        ("2625", "2500"),
        # 5-03: 1 000,01 × 5 000 / 5 250 = 952,390…, od połowy do grosza 952,39.
        ("1000.01", "952.39"),
        # 5-04: 5 249,99 daje 4 999,990…, czyli 4 999,99.
        ("5249.99", "4999.99"),
        # 5-04: pełna zapłata daje co do grosza całą należność 5 000.
        ("5250", "5000"),
        # 5-04: nadpłata ponad ratę nie przekracza należności raty 5 000.
        ("5250.01", "5000"),
    ],
)
def test_podzial_raty_rata_5250_z_odsetkami_250(zaplacono: str, oczekiwana: str) -> None:
    naleznosc, zaplacona = _podzial("5250", "250", zaplacono)
    assert naleznosc == Decimal("5000")
    assert zaplacona == Decimal(oczekiwana)


def test_podzial_raty_bez_odsetek_zaplacono_300_daje_300() -> None:
    # 5-05: rata 1 000 bez odsetek, zapłacono 300, więc należność zapłacona to 300.
    naleznosc, zaplacona = _podzial("1000", "0", "300")
    assert naleznosc == Decimal("1000")
    assert zaplacona == Decimal("300")
