"""`wzor_terminu` wybiera wersję tą samą drogą co `termin`, więc opis i policzony termin zgadzają się.

Dane są fikcyjne. Termin zmienia wzór 1.01.2027, a po 30.06.2027 jest uchylony.
"""

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.przepisy import _opis_terminu
from eliczydlo.przepisy.terminy import DzienMiesiaca, Przesuniecie, policz, przesun
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.odmowa import Odmowa

_KLUCZ = "rdzen.termin_zmiany"
_ZDARZENIE = date(2026, 12, 15)

_TERMIN = """
[[termin]]
klucz = "rdzen.termin_zmiany"
nazwa = "Termin zmiany"
gdzie_szukac = "rozporządzenie testowe"

[[termin.wersja]]
od = 2026-01-01
do = 2026-12-31
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 1" }
koniec = "nastepna_wartosc"
wzor = { typ = "dzien_miesiaca", miesiecy_po = 1, dzien = 10 }
przesuniecie = "BRAK"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 1" }]

[[termin.wersja]]
od = 2027-01-01
do = 2027-06-30
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 2" }
koniec = "uchylony"
wzor = { typ = "dzien_miesiaca", miesiecy_po = 1, dzien = 20 }
przesuniecie = "NASTEPNY_ROBOCZY"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 2" }]
"""


def _zbior(tmp_path: Path) -> ZbiorPrzepisow:
    (tmp_path / "rdzen.toml").write_text(_TERMIN, encoding="utf-8")
    return wczytaj(tmp_path)


@pytest.mark.parametrize(
    ("dzien", "wzor", "przesuniecie"),
    [
        pytest.param(date(2026, 12, 31), DzienMiesiaca(1, 10), Przesuniecie.BRAK, id="przed_zmiana_wersji"),
        pytest.param(date(2027, 1, 1), DzienMiesiaca(1, 20), Przesuniecie.NASTEPNY_ROBOCZY, id="dzien_zmiany_wersji"),
    ],
)
def test_wzor_terminu_dnia_przed_i_po_zmianie_wersji(
    tmp_path: Path, dzien: date, wzor: DzienMiesiaca, przesuniecie: Przesuniecie
) -> None:
    zbior = _zbior(tmp_path)

    wzor_zwrocony, przesuniecie_zwrocone, najwczesniej = zbior.wzor_terminu(_KLUCZ, dzien)
    termin = zbior.termin(_KLUCZ, _ZDARZENIE, wersja_na=dzien)

    assert wzor_zwrocony == wzor
    assert przesuniecie_zwrocone is przesuniecie
    assert najwczesniej is None
    # Wzór z `wzor_terminu` daje ten sam termin co `termin` dla tego samego dnia.
    assert policz(wzor_zwrocony, _ZDARZENIE) == termin.dzien_ustawowy
    assert przesun(termin.dzien_ustawowy, przesuniecie_zwrocone) == termin.dzien


def test_wzor_terminu_przepisu_nie_obowiazujacego_odmawia_jak_termin(tmp_path: Path) -> None:
    zbior = _zbior(tmp_path)
    dzien = date(2027, 7, 1)

    with pytest.raises(Odmowa) as z_termin:
        zbior.termin(_KLUCZ, _ZDARZENIE, wersja_na=dzien)
    with pytest.raises(Odmowa) as z_wzoru:
        zbior.wzor_terminu(_KLUCZ, dzien)

    assert z_termin.value.kod == "przepisy.nie_obowiazuje"
    assert z_wzoru.value.kod == z_termin.value.kod


def test_wzor_terminu_przed_pierwsza_wersja_odmawia_jak_termin(tmp_path: Path) -> None:
    zbior = _zbior(tmp_path)
    dzien = date(2025, 12, 31)

    with pytest.raises(Odmowa) as z_termin:
        zbior.termin(_KLUCZ, _ZDARZENIE, wersja_na=dzien)
    with pytest.raises(Odmowa) as z_wzoru:
        zbior.wzor_terminu(_KLUCZ, dzien)

    # Przed pierwszą wersją przepis nie ma granicy `wprowadzony`, więc to brak wartości, a nie nie_obowiazuje.
    assert z_wzoru.value.kod == z_termin.value.kod == "przepisy.brak_wartosci"


@pytest.mark.parametrize(
    ("dzien", "poczatek_opisu", "dzien_ustawowy"),
    [
        pytest.param(date(2026, 12, 31), "10. dnia miesiąca", date(2027, 1, 10), id="przed_zmiana_wersji"),
        pytest.param(date(2027, 1, 1), "20. dnia miesiąca", date(2027, 1, 20), id="dzien_zmiany_wersji"),
    ],
)
def test_opis_terminu_i_termin_biora_te_sama_wersje_w_dniu_zmiany(
    tmp_path: Path, dzien: date, poczatek_opisu: str, dzien_ustawowy: date
) -> None:
    zbior = _zbior(tmp_path)

    opis = _opis_terminu(zbior, _KLUCZ, dzien)
    termin = zbior.termin(_KLUCZ, _ZDARZENIE, wersja_na=dzien)

    # Opis na ekranie i policzony termin czytają tę samą wersję, więc dają ten sam dzień wzoru.
    assert opis.startswith(poczatek_opisu)
    assert termin.dzien_ustawowy == dzien_ustawowy


def test_opis_terminu_bez_wersji_na_dzien_jest_pusty(tmp_path: Path) -> None:
    zbior = _zbior(tmp_path)
    dzien = date(2027, 7, 1)

    # Brak wersji to odmowa z `wzor_terminu`, a ekran dostaje pusty opis jak dotad.
    assert _opis_terminu(zbior, _KLUCZ, dzien) == ""
