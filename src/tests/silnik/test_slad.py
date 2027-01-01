"""Ślad: termin wraca z pary ustaleń, brak klucza to błąd, a kolumna wiersza to ostatni człon klucza."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import WierszSladu
from przepisy_rachunku import PrzepisyRachunku

JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)


def _rachunek() -> Rachunek:
    return Rachunek(JDG_KPIR, date(2027, 1, 31), PrzepisyRachunku(), "test:termin", policz)


def test_termin_wraca_z_pary_ustalen_z_dniem_ustawowym() -> None:
    r = _rachunek()
    r.termin("test.termin_zaliczki", date(2027, 1, 31), jako="termin")

    obliczenie = r.wynik()

    termin = obliczenie.termin("termin")
    assert termin is not None
    assert termin.klucz == "termin"
    assert termin.dzien_ustawowy == date(2027, 2, 20)
    assert termin.dzien == date(2027, 2, 22)
    assert obliczenie.termin("brak") is None


def test_brak_kwoty_to_blad_klucza() -> None:
    r = _rachunek()
    obliczenie = r.wynik(r.dana("a", "A", Decimal("1"), Jednostka.ZL))

    with pytest.raises(KeyError):
        obliczenie.kwota("brak")


def test_kolumna_wiersza_to_ostatni_czlon_klucza() -> None:
    kolumna = _rachunek().dana("test.skala/A/kwota", "Kwota z progu", Decimal("40"), Jednostka.ZL)

    assert WierszSladu(kod="A", nazwa="Próg A", kwoty=(kolumna,)).kwota("kwota") is kolumna
