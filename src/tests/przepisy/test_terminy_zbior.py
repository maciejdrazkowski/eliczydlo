"""`ZbiorPrzepisow.termin`: wersja z dnia zdarzenia, odmowy i termin z prawdziwych danych."""

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.terminy import JednostkaOdstepu, Odstep, policz
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kwoty import Jednostka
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


def test_wynagrodzenie_z_31_12_2026_wypada_w_niedziele_i_wyplaca_sie_w_piatek() -> None:
    # Termin do 10. dnia stycznia to niedziela, a art. 85 § 3 KP cofa wypłatę na dzień poprzedzający. Sobota 9.01
    # nie jest ustawowo dniem wolnym (art. 151 9 § 1 KP), więc wynik 8.01 zakłada rozkład bez pracy w sobotę.
    termin = wczytaj().termin("place.wynagrodzenie_termin_wyplaty_dnia", date(2026, 12, 31))
    assert termin.dzien_ustawowy == date(2027, 1, 10)
    assert termin.dzien == date(2027, 1, 8)
    assert termin.podstawy == (
        Podstawa(eli="DU/1974/141", jednostka="art. 85 § 2"),
        Podstawa(eli="DU/1974/141", jednostka="art. 85 § 3"),
    )


def test_zaw_nr_po_zleceniu_w_sobote_przesuwa_sie_na_poniedzialek() -> None:
    # 7 dni od 2.01.2027 (sobota) to sobota 9.01; art. 12 § 5 Ordynacji przenosi koniec na następny dzień: 11.01.
    termin = wczytaj().termin("bank.biala_lista_dni_zaw_nr", date(2027, 1, 2))
    assert termin.dzien_ustawowy == date(2027, 1, 9)
    assert termin.dzien == date(2027, 1, 11)


def test_informacja_sme_po_15_dniach_roboczych_a_nie_kalendarzowych() -> None:
    # Art. 113b ust. 17 VAT: 15 dni roboczych od przekroczenia 1.03.2027. Bez marca świąt: 22.03.2027.
    termin = wczytaj().termin("vat.sme_dni_informacji_po_przekroczeniu", date(2027, 3, 1))
    assert termin.dzien_ustawowy == date(2027, 3, 22)
    assert termin.dzien == date(2027, 3, 22)


def test_limit_sme_jest_w_euro() -> None:
    # Art. 113a ust. 1 pkt 1 i art. 113b ust. 1 VAT: 100 000 euro, nie złote.
    assert wczytaj().wartosc("vat.sme_limit_obrotu_ue", date(2027, 1, 1)).jednostka is Jednostka.EUR


def test_zaw_nr_do_konca_2026_opiera_sie_na_zwolnieniu_pit_i_cit() -> None:
    # Ostatni dzień 2026 r.: ust. 4 pkt 1 w art. 22p PIT i art. 15d CIT jeszcze obowiązuje, więc oba są podstawą.
    termin = wczytaj().termin("bank.biala_lista_dni_zaw_nr", date(2026, 12, 31))
    assert termin.podstawy == (
        Podstawa(eli="DU/1997/926", jednostka="art. 117ba § 3 pkt 2"),
        Podstawa(eli="DU/1997/926", jednostka="art. 12 § 5"),
        Podstawa(eli="DU/1991/350", jednostka="art. 22p ust. 4 pkt 1"),
        Podstawa(eli="DU/1992/86", jednostka="art. 15d ust. 4 pkt 1"),
    )


def test_zaw_nr_od_1_01_2027_zostaje_tylko_ordynacja() -> None:
    # Od 1.01.2027 ust. 4 w art. 22p PIT i art. 15d CIT jest uchylony (DU/2026/1371: art. 1 pkt 2 lit. c, art. 2 pkt 4 lit. c).
    termin = wczytaj().termin("bank.biala_lista_dni_zaw_nr", date(2027, 1, 1))
    assert termin.podstawy == (
        Podstawa(eli="DU/1997/926", jednostka="art. 117ba § 3 pkt 2"),
        Podstawa(eli="DU/1997/926", jednostka="art. 12 § 5"),
    )
