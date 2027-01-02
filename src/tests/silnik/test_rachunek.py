"""Rachunek: jeden fakt na dwa dni, jednostki i kursy, klucze śladu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.rachunek import Rachunek
from przepisy_rachunku import PrzepisyRachunku

JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


def _rachunek() -> Rachunek:
    return Rachunek(JDG_KPIR, date(2026, 11, 3), PrzepisyRachunku(), "test:regula", policz)


def test_ten_sam_fakt_na_dwa_dni_z_jako() -> None:
    r = _rachunek()

    prog_umowy = r.przepis("test.prog", date(2026, 11, 2), jako="prog_umowy")
    prog = r.przepis("test.prog", date(2026, 11, 3))

    assert prog_umowy.klucz == "prog_umowy"
    assert prog_umowy.wartosc == Decimal("1000")
    assert prog.klucz == "test.prog"
    assert prog.wartosc == Decimal("3000")


def test_drugi_odczyt_tego_samego_klucza_bez_jako_to_blad() -> None:
    r = _rachunek()
    r.przepis("test.prog", date(2026, 11, 2))

    with pytest.raises(ValueError, match="test.prog"):
        r.przepis("test.prog", date(2026, 11, 3))


def test_jednostki_kursy_i_zero_w_jednostce() -> None:
    r = _rachunek()
    zl = Jednostka.ZL

    iloczyn = r.iloczyn(
        "iloczyn",
        "Iloczyn",
        r.dana("a", "A", Decimal("3001"), zl),
        r.dana("b", "B", Decimal("0.02"), Jednostka.ULAMEK),
    )
    assert iloczyn.wartosc == Decimal("60.02")
    assert iloczyn.jednostka is zl
    assert len(iloczyn.skladniki) == 2

    udzial = r.iloraz("udzial", "Udział", r.dana("c", "C", Decimal("30"), zl), r.dana("d", "D", Decimal("120"), zl))
    assert udzial.wartosc == Decimal("0.25")
    assert udzial.jednostka is Jednostka.ULAMEK

    eur = r.dana("eur", "EUR", Decimal("100"), Jednostka.EUR)
    kurs_eur = r.dana("kurs_eur", "Kurs euro", Decimal("4.30"), Jednostka.ZL_ZA_EUR)
    przeliczone = r.przelicz("przeliczone", "Przeliczone na złote", eur, kurs_eur)
    assert przeliczone.wartosc == Decimal("430")
    assert przeliczone.jednostka is zl

    na_euro = r.na_euro(
        "na_euro",
        "Złote na euro",
        r.dana("zl", "Złote", Decimal("850.00"), zl),
        r.dana("kurs", "Kurs", Decimal("4.25"), Jednostka.ZL_ZA_EUR),
    )
    assert na_euro.wartosc == Decimal("200")
    assert na_euro.jednostka is Jednostka.EUR

    # Kurs EBC podaje, ile jednostek waluty daje 1 euro, więc 100 jednostek to 100 / 4 euro.
    waluta_na_euro = r.na_euro(
        "waluta_na_euro",
        "Waluta na euro",
        r.dana("waluta", "Waluta", Decimal("100"), Jednostka.WALUTA),
        r.dana("kurs_waluty", "Kurs waluty", Decimal("4.00"), Jednostka.WALUTA_ZA_EUR),
    )
    assert waluta_na_euro.wartosc == Decimal("25")
    assert waluta_na_euro.jednostka is Jednostka.EUR

    with pytest.raises(ValueError):
        r.suma("mieszana", "Złote i euro", przeliczone, eur)

    dojazd = r.iloczyn(
        "dojazd",
        "Dojazd",
        r.dana("stawka_km", "Stawka za kilometr", Decimal("1.15"), zl),
        r.dana("km", "Kilometry", Decimal("120"), Jednostka.KILOMETRY),
    )
    assert dojazd.wartosc == Decimal("138.00")
    assert dojazd.jednostka is zl

    zero = r.zero("zero", "Zero", "brak podstawy", (), jednostka=Jednostka.EUR)
    assert zero.wartosc == 0
    assert zero.jednostka is Jednostka.EUR
    assert zero.wzor == "brak podstawy"
