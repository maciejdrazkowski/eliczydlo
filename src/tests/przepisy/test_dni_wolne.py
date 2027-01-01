"""Dni wolne z rozporządzeń i przesunięcie terminu na dzień roboczy: punkty „Przyjęcie” z N11-3-2 (fakty O2-001, 002, 007 do 013)."""

from datetime import date

import pytest

from eliczydlo.przepisy import kalendarz
from eliczydlo.przepisy.kalendarz import DzienWolny, czy_roboczy, dni_wolne
from eliczydlo.przepisy.terminy import JednostkaOdstepu, Odstep, Przesuniecie, policz, przesun
from eliczydlo.silnik.podstawa import Podstawa

# Daty Wielkanocy z niezależnej tabeli, a nie z algorytmu z kodu. Ta sama lista jest w test_kalendarz.py.
_WIELKANOC = [
    (2024, date(2024, 3, 31)),
    (2025, date(2025, 4, 20)),
    (2026, date(2026, 4, 5)),
    (2027, date(2027, 3, 28)),
    (2028, date(2028, 4, 16)),
    (2029, date(2029, 4, 1)),
    (2030, date(2030, 4, 21)),
    (2031, date(2031, 4, 13)),
    (2032, date(2032, 3, 28)),
]

# O2-007: dni wolne roku 2027 wymienione w fakcie, bez Wielkanocy i Wigilii, które mają własne fakty.
_WOLNE_2027 = [
    date(2027, 1, 1),
    date(2027, 1, 6),
    date(2027, 5, 1),
    date(2027, 5, 3),
    date(2027, 8, 15),
    date(2027, 11, 1),
    date(2027, 11, 11),
    date(2027, 12, 25),
    date(2027, 12, 26),
]


@pytest.mark.parametrize(("rok", "wielkanoc"), _WIELKANOC)
def test_wielkanoc_jest_dniem_wolnym_z_tabeli_dat(rok: int, wielkanoc: date) -> None:
    assert wielkanoc in dni_wolne(rok)


def test_o2_001_termin_w_sobote_8_05_2027_przesuwa_sie_na_10_05_2027() -> None:
    assert przesun(date(2027, 5, 8), Przesuniecie.NASTEPNY_ROBOCZY) == date(2027, 5, 10)


def test_o2_002_7_dni_od_24_12_2026_konczy_sie_31_12_2026() -> None:
    assert policz(Odstep(JednostkaOdstepu.DNI, 7, False), date(2026, 12, 24)) == date(2026, 12, 31)


@pytest.mark.parametrize("dzien", _WOLNE_2027)
def test_o2_007_dni_wolne_2027_sa_w_zbiorze(dzien: date) -> None:
    assert dzien in dni_wolne(2027)


def test_o2_008_28_i_29_03_2027_sa_wolne() -> None:
    assert date(2027, 3, 28) in dni_wolne(2027)
    assert date(2027, 3, 29) in dni_wolne(2027)


def test_o2_009_28_03_2027_plus_49_dni_to_16_05_2027() -> None:
    assert policz(Odstep(JednostkaOdstepu.DNI, 49, False), date(2027, 3, 28)) == date(2027, 5, 16)


def test_o2_010_28_03_2027_plus_60_dni_to_27_05_2027_a_termin_przechodzi_na_28_05_2027() -> None:
    dzien = policz(Odstep(JednostkaOdstepu.DNI, 60, False), date(2027, 3, 28))
    assert dzien == date(2027, 5, 27)
    assert przesun(dzien, Przesuniecie.NASTEPNY_ROBOCZY) == date(2027, 5, 28)


def test_o2_011_24_12_2024_jest_roboczy_a_24_12_2025_wolny() -> None:
    assert czy_roboczy(date(2024, 12, 24)) is True
    assert czy_roboczy(date(2025, 12, 24)) is False


def test_o2_012_niedziela_9_05_2027_i_sobota_8_05_2027_nie_sa_robocze() -> None:
    assert czy_roboczy(date(2027, 5, 9)) is False
    assert czy_roboczy(date(2027, 5, 8)) is False


def test_o2_013_dzien_z_rozporzadzenia_przesuwa_termin_a_bez_niego_nie(monkeypatch: pytest.MonkeyPatch) -> None:
    dzien = date(2027, 5, 12)
    assert przesun(dzien, Przesuniecie.NASTEPNY_ROBOCZY) == dzien
    # Dane fikcyjne: rozporządzenie o tym numerze nie istnieje i służy tylko do sprawdzenia mechanizmu.
    fikcyjny = DzienWolny(dzien, Podstawa("DU/2099/1", "art. 1a ust. 1"))
    monkeypatch.setattr(kalendarz, "DNI_Z_ROZPORZADZEN", (fikcyjny,))
    assert przesun(dzien, Przesuniecie.NASTEPNY_ROBOCZY) == date(2027, 5, 13)
