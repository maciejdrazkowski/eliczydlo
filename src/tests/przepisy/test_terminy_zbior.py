"""`ZbiorPrzepisow.termin`: wersja z dnia zdarzenia, odmowy i termin z prawdziwych danych."""

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.terminy import JednostkaOdstepu, Odstep, policz
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa

_TERMIN_DWIE_WERSJE = b"""
[[termin]]
klucz = "rdzen.termin_testowy"
nazwa = "Termin testowy"

[[termin.wersja]]
od = 2027-01-01
do = 2027-12-31
koniec = "nastepna_wartosc"
od_rodzaj = "wprowadzony"
od_podstawa = { eli = "DU/1997/926", jednostka = "art. 1" }
wzor = { typ = "po_dniach", liczba = 7 }
przesuniecie = "BRAK"
podstawy = [{ eli = "DU/1997/926", jednostka = "art. 1" }]

[[termin.wersja]]
od = 2028-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1997/926", jednostka = "art. 2" }
wzor = { typ = "po_dniach", liczba = 14 }
przesuniecie = "NASTEPNY_ROBOCZY"
najwczesniej = { typ = "po_dniach", liczba = 1 }
podstawy = [{ eli = "DU/1997/926", jednostka = "art. 2" }]
"""

_TERMIN_ZLE_PRZESUNIECIE = _TERMIN_DWIE_WERSJE.replace(b'"BRAK"', b'"OB"')


def test_termin_liczy_od_zdarzenia_z_wersji_tego_dnia(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_TERMIN_DWIE_WERSJE)
    termin = wczytaj(tmp_path).termin("rdzen.termin_testowy", date(2027, 1, 10))
    assert termin.klucz == "rdzen.termin_testowy"
    assert termin.nazwa == "Termin testowy"
    assert termin.najwczesniej is None
    assert termin.dzien_ustawowy == date(2027, 1, 17)
    # Przesunięcie BRAK nie przesuwa niedzieli, bo ten termin upływa także w dzień wolny.
    assert termin.dzien == date(2027, 1, 17)
    assert termin.podstawy == (Podstawa(eli="DU/1997/926", jednostka="art. 1"),)


def test_druga_wersja_z_przesunieciem_i_najwczesniej(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_TERMIN_DWIE_WERSJE)
    termin = wczytaj(tmp_path).termin("rdzen.termin_testowy", date(2028, 1, 1))
    # 15.01.2028 to sobota, więc termin przechodzi na poniedziałek 17.01.2028.
    assert termin.dzien_ustawowy == date(2028, 1, 15)
    assert termin.dzien == date(2028, 1, 17)
    assert termin.najwczesniej == date(2028, 1, 2)


def test_wersja_na_wybiera_wersje_a_termin_liczy_od_zdarzenia(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_TERMIN_DWIE_WERSJE)
    termin = wczytaj(tmp_path).termin("rdzen.termin_testowy", date(2027, 1, 10), wersja_na=date(2028, 1, 1))
    assert termin.dzien_ustawowy == date(2027, 1, 24)
    assert termin.dzien == date(2027, 1, 25)


def test_przed_pierwsza_wersja_to_odmowa_nie_obowiazuje(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_TERMIN_DWIE_WERSJE)
    with pytest.raises(Odmowa) as blad:
        wczytaj(tmp_path).termin("rdzen.termin_testowy", date(2026, 12, 31))
    assert blad.value.kod == "przepisy.nie_obowiazuje"


def test_nieznane_przesuniecie_to_blad_danych(tmp_path: Path) -> None:
    (tmp_path / "rdzen.toml").write_bytes(_TERMIN_ZLE_PRZESUNIECIE)
    with pytest.raises(ValueError):
        wczytaj(tmp_path).termin("rdzen.termin_testowy", date(2027, 1, 10))


def test_termin_z_kluczem_faktu_to_blad_wywolania() -> None:
    with pytest.raises(KeyError):
        wczytaj().termin("rdzen.minimalne_wynagrodzenie", date(2027, 1, 10))


def test_rdzen_dzien_roboczy_z_danych_10_01_2027_daje_11_01_2027() -> None:
    termin = wczytaj().termin("rdzen.dzien_roboczy", date(2027, 1, 10))
    assert termin.dzien_ustawowy == date(2027, 1, 10)
    assert termin.dzien == date(2027, 1, 11)
    assert termin.podstawy == (Podstawa(eli="DU/1997/926", jednostka="art. 12 § 5"),)


def test_rdzen_dzien_roboczy_przed_stanem_tekstu_to_brak_wartosci() -> None:
    # Najstarszy przeczytany tekst art. 12 § 5 ma stan z 21.04.2026, więc wcześniej nie znamy wartości.
    with pytest.raises(Odmowa) as blad:
        wczytaj().termin("rdzen.dzien_roboczy", date(2026, 4, 20))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_5_dni_od_5_01_2027_i_dzien_roboczy_daja_11_01_2027() -> None:
    # Termin z liczbą dni liczy się bez nowej metody: przesunięcie z zapisu, potem dzień roboczy z danych.
    dzien = policz(Odstep(JednostkaOdstepu.DNI, 5, False), date(2027, 1, 5))
    assert dzien == date(2027, 1, 10)
    assert wczytaj().termin("rdzen.dzien_roboczy", dzien).dzien == date(2027, 1, 11)
