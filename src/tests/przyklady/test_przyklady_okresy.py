"""`[[okres]]`: obowiązywanie z przepisów, źródło `okres.<id>` i błędy kształtu.

Daty i wartości są z tekstu danych przepisów: `pit.internet_bez_ulgi` obowiązuje od 1.01.2027, a przed tą datą nie.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy import zbior
from przyklady.format import BladPrzykladu, Przyklad, wczytaj
from przyklady.kalkulator import sprawdz_rachunek
from przyklady.kontrola import _akty_wersji_faktow, _klucze_wrazliwosci
from przyklady.uruchom import (
    PrzepisySledzone,
    PrzepisyZmienione,
    _porownaj_fakty,
    _porownaj_odczyty,
    _porownaj_okresy,
)
from tests.przyklady.przyklad_tymczasowy import zapisz

_OKRES = '[[okres]]\nid = "ulga"\nklucz = "pit.internet_bez_ulgi"\nwartosc = {wartosc}\npodstawy = [1]\n'
_KLUCZ_ULGI = "pit.internet_bez_ulgi"


def _przyklad(tmp_path: Path, tresc: str, na_dzien: str = "2027-06-30") -> Przyklad:
    # Nagłówek z `na_dzien = 2027-03-31` dokłada `zapisz`, więc dzień podmienia się w całym pliku, nie w samej treści.
    plik = zapisz(tmp_path, (), tresc)
    plik.write_text(plik.read_text(encoding="utf-8").replace("na_dzien = 2027-03-31", f"na_dzien = {na_dzien}"), encoding="utf-8")
    return wczytaj(plik)


def _z_okresem(tmp_path: Path, wartosc: str, na_dzien: str = "2027-06-30") -> Przyklad:
    return _przyklad(tmp_path, _OKRES.format(wartosc=wartosc), na_dzien)


def test_okres_zostaje_w_przykladzie(tmp_path: Path) -> None:
    p = _z_okresem(tmp_path, "true")
    assert len(p.okresy) == 1
    assert p.okresy[0].klucz == _KLUCZ_ULGI
    assert p.okresy[0].wartosc is True
    assert p.okresy[0].dzien is None


def test_okres_z_dniem_niesie_dzien(tmp_path: Path) -> None:
    tresc = _OKRES.format(wartosc="true").replace('podstawy = [1]', 'dzien = 2027-01-01\npodstawy = [1]')
    p = _przyklad(tmp_path, tresc)
    assert p.okresy[0].dzien == date(2027, 1, 1)


def test_okres_z_wartoscia_innej_niz_bool_jest_bledem(tmp_path: Path) -> None:
    with pytest.raises(BladPrzykladu) as blad:
        _z_okresem(tmp_path, '"tak"')
    assert blad.value.pole == "okres.1.wartosc"


def test_okres_i_fakt_nie_moga_miec_tego_samego_id(tmp_path: Path) -> None:
    tresc = (
        '[[fakt]]\nid = "ulga"\nklucz = "pit.br_limit_podstawowy"\nwartosc = "1"\npodstawy = [1]\n'
        + _OKRES.format(wartosc="true")
    )
    with pytest.raises(BladPrzykladu) as blad:
        _przyklad(tmp_path, tresc)
    assert blad.value.pole == "fakt.id"


def test_okres_zgodny_z_przepisami_od_dnia_obowiazywania(tmp_path: Path) -> None:
    assert _porownaj_okresy(_z_okresem(tmp_path, "true"), zbior.wczytaj()) == []


def test_okres_przed_obowiazywaniem_ma_wartosc_false(tmp_path: Path) -> None:
    p = _z_okresem(tmp_path, "false", na_dzien="2026-12-31")
    assert _porownaj_okresy(p, zbior.wczytaj()) == []


def test_okres_z_bledna_wartoscia_jest_bledem(tmp_path: Path) -> None:
    bledy = _porownaj_okresy(_z_okresem(tmp_path, "false"), zbior.wczytaj())
    assert bledy and "okres pit.internet_bez_ulgi ma False, przepisy dają True" in bledy[0]


def test_okres_przed_obowiazywaniem_z_wartoscia_true_jest_bledem(tmp_path: Path) -> None:
    bledy = _porownaj_okresy(_z_okresem(tmp_path, "true", na_dzien="2026-12-31"), zbior.wczytaj())
    assert bledy and "przepisy dają False" in bledy[0]


def test_fakt_wskazujacy_okres_dostaje_rade(tmp_path: Path) -> None:
    tresc = '[[fakt]]\nid = "ulga"\nklucz = "pit.internet_bez_ulgi"\nwartosc = true\npodstawy = [1]\n'
    bledy = _porownaj_fakty(_przyklad(tmp_path, tresc), zbior.wczytaj())
    assert bledy and "to okres, zapisz go w [[okres]]" in bledy[0]


def test_okres_wskazujacy_fakt_dostaje_rade(tmp_path: Path) -> None:
    tresc = _OKRES.format(wartosc="true").replace(_KLUCZ_ULGI, "pit.br_limit_podstawowy")
    bledy = _porownaj_okresy(_przyklad(tmp_path, tresc), zbior.wczytaj())
    assert bledy and "to fakt, zapisz go w [[fakt]]" in bledy[0]


def test_regula_czytajaca_okres_wymaga_okresu_w_przykladzie(tmp_path: Path) -> None:
    przepisy = zbior.wczytaj()
    sledzone = PrzepisySledzone(przepisy)
    sledzone.obowiazuje(_KLUCZ_ULGI, date(2027, 6, 30))
    z_okresem = _z_okresem(tmp_path, "true")
    assert _porownaj_odczyty(z_okresem, sledzone) == []
    bez_okresu = replace(z_okresem, okresy=())
    assert _porownaj_odczyty(bez_okresu, sledzone) != []


def test_wrazliwosc_widzi_zmiane_okresu(tmp_path: Path) -> None:
    przepisy = zbior.wczytaj()
    sledzone = PrzepisySledzone(przepisy)
    sledzone.obowiazuje(_KLUCZ_ULGI, date(2027, 6, 30))
    p = _z_okresem(tmp_path, "true")
    assert _KLUCZ_ULGI in _klucze_wrazliwosci((p,), (_KLUCZ_ULGI,), ())
    zmieniony = PrzepisyZmienione(przepisy, _KLUCZ_ULGI, 1)
    assert zmieniony.obowiazuje(_KLUCZ_ULGI, date(2027, 6, 30)).obowiazuje is False


def test_cytat_okresu_bierze_akt_z_wersji(tmp_path: Path) -> None:
    p = _z_okresem(tmp_path, "true")
    assert "DU/2026/1541" in _akty_wersji_faktow(p, zbior.wczytaj())


def test_okres_jako_zrodlo_przyjmij_daje_wartosc_okresu(tmp_path: Path) -> None:
    tresc = (
        _OKRES.format(wartosc="true")
        + '[[rachunek]]\nkrok = "ulga"\ndzialanie = "przyjmij"\nz = ["okres.ulga"]\nwynik = true\npodstawy = [1]\n'
    )
    assert sprawdz_rachunek(_przyklad(tmp_path, tresc)) == ()


def test_okres_jako_zrodlo_przyjmij_z_bledna_wartoscia_jest_bledem(tmp_path: Path) -> None:
    tresc = (
        _OKRES.format(wartosc="true")
        + '[[rachunek]]\nkrok = "ulga"\ndzialanie = "przyjmij"\nz = ["okres.ulga"]\nwynik = false\npodstawy = [1]\n'
    )
    bledy = sprawdz_rachunek(_przyklad(tmp_path, tresc))
    assert bledy and "wyliczono True, zapisano False" in bledy[0]
