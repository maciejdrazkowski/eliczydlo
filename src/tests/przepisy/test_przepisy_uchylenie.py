"""Wersja uchylona: po dniu `do` nie ma wartości, a przepis nie obowiązuje.

`nastepna_wartosc` bez następnej wersji to co innego: brak danych, a nie uchylenie.
Dane są fikcyjne, żeby test dotyczył tylko reguły po `do`.
"""

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.odmowa import Odmowa

_FAKT = """
[[fakt]]
klucz = "rdzen.stawka_uchylona"
nazwa = "Stawka uchylona"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"
gdzie_szukac = "rozporządzenie testowe"

[[fakt.wersja]]
od = 2026-01-01
do = 2026-06-30
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 1" }
koniec = "KONIEC"
wartosc = "100"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 1" }]
"""


def _zbior(tmp_path: Path, koniec: str) -> ZbiorPrzepisow:
    (tmp_path / "rdzen.toml").write_text(_FAKT.replace("KONIEC", koniec), encoding="utf-8")
    return wczytaj(tmp_path)


def test_po_uchyleniu_wartosc_daje_nie_obowiazuje(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        _zbior(tmp_path, "uchylony").wartosc("rdzen.stawka_uchylona", date(2026, 7, 1))
    assert blad.value.kod == "przepisy.nie_obowiazuje"


def test_po_uchyleniu_obowiazuje_to_false_bez_okna(tmp_path: Path) -> None:
    stosowanie = _zbior(tmp_path, "uchylony").obowiazuje("rdzen.stawka_uchylona", date(2026, 7, 1))
    assert stosowanie.obowiazuje is False
    assert stosowanie.okno is None


def test_ostatni_dzien_przed_uchyleniem_ma_wartosc(tmp_path: Path) -> None:
    zbior = _zbior(tmp_path, "uchylony")
    assert str(zbior.wartosc("rdzen.stawka_uchylona", date(2026, 6, 30)).wartosc) == "100"
    assert zbior.obowiazuje("rdzen.stawka_uchylona", date(2026, 6, 30)).obowiazuje is True


def test_nastepna_wartosc_po_do_to_brak_danych_a_nie_uchylenie(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        _zbior(tmp_path, "nastepna_wartosc").wartosc("rdzen.stawka_uchylona", date(2026, 7, 1))
    assert blad.value.kod == "przepisy.brak_wartosci"
