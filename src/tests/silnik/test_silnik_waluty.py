"""Przelicz w silniku: waluta razy kurs za walutę daje złote, a pozostałe pary to błąd programu."""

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
    return Rachunek(JDG_KPIR, date(2026, 3, 10), PrzepisyRachunku(), "test:waluty", policz)


# 10 wal. razy 4,25 zł za walutę to 42,50 zł.
def test_przelicz_waluta_razy_kurs_za_walute_daje_zlote() -> None:
    r = _rachunek()
    kwota = r.dana("kwota", "Kwota", Decimal("10"), Jednostka.WALUTA)
    kurs = r.dana("kurs", "Kurs", Decimal("4.25"), Jednostka.ZL_ZA_WALUTE)
    wynik = r.przelicz("wartosc", "Wartość", kwota, kurs)
    assert wynik.wartosc == Decimal("42.50")
    assert wynik.jednostka is Jednostka.ZL


# Euro z kursem za walutę albo waluta z kursem za euro to błąd programu, a nie przeliczenie.
@pytest.mark.parametrize(
    ("jednostka_kwoty", "jednostka_kursu"),
    [(Jednostka.EUR, Jednostka.ZL_ZA_WALUTE), (Jednostka.WALUTA, Jednostka.ZL_ZA_EUR)],
)
def test_przelicz_innej_pary_jednostek_to_blad_programu(
    jednostka_kwoty: Jednostka, jednostka_kursu: Jednostka
) -> None:
    r = _rachunek()
    kwota = r.dana("kwota", "Kwota", Decimal("10"), jednostka_kwoty)
    kurs = r.dana("kurs", "Kurs", Decimal("4.25"), jednostka_kursu)
    with pytest.raises(ValueError):
        r.przelicz("wartosc", "Wartość", kwota, kurs)
