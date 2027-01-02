"""Kody tytułu ubezpieczenia i wykazy urzędów: wartości z przykładów N01-3-11, bez liczenia ich funkcją testowaną."""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import date

import pytest

from eliczydlo.moduly.rdzen.dane_kody import WykazUrzedow
from eliczydlo.moduly.rdzen.usluga_kody import (
    nazwa_kodu_tytulu,
    pelny_kod_tytulu,
    urzad_z_wykazu,
    urzedy,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import kontekst_testowy

# Dwanaście kodów tabeli z opisu kroku, w kolejności opisu.
KODY_TYTULU: tuple[str, ...] = (
    "0110",
    "0411",
    "0510",
    "0511",
    "0512",
    "0540",
    "0543",
    "0570",
    "0572",
    "0590",
    "0592",
    "2250",
)


def _kontekst() -> Kontekst:
    return dataclasses.replace(kontekst_testowy(sqlite3.connect(":memory:")), przepisy=wczytaj())


def test_t01_kod_z_prawem_i_bez_niepelnosprawnosci() -> None:
    assert pelny_kod_tytulu(_kontekst(), date(2026, 4, 30), "0510", "1", "0") == "051010"


def test_t02_kod_bez_prawa_z_umiarkowanym_stopniem() -> None:
    assert pelny_kod_tytulu(_kontekst(), date(2026, 5, 31), "0110", "0", "2") == "011002"


def test_t03_kod_z_wersji_pierwszej_przed_30_04_2026() -> None:
    assert pelny_kod_tytulu(_kontekst(), date(2026, 4, 29), "0590", "0", "0") == "059000"


def test_t04_skladka_za_styczen_2026_bierze_kody_z_okresu() -> None:
    # Dokument złożony w maju czyta kody z okresu, którego dotyczy, a nie z dnia złożenia (§ 5 DU/2026/518).
    assert pelny_kod_tytulu(_kontekst(), date(2026, 1, 31), "0590", "0", "0") == "059000"


def test_t12_wspolnik_jednoosobowej_zoo_ma_kod_0543_od_2027() -> None:
    # Kod 0543 z załącznika nr 24 do DU/2026/518 (wspólnik jednoosobowej spółki z o.o.) jest w wykazie od 1.01.2027.
    assert pelny_kod_tytulu(_kontekst(), date(2027, 1, 1), "0543", "0", "0") == "054300"


def test_t05_nieznany_kod_daje_none_i_odmowe() -> None:
    kontekst = _kontekst()

    assert nazwa_kodu_tytulu(kontekst, "9999", date(2026, 12, 31)) is None
    with pytest.raises(Odmowa) as blad:
        pelny_kod_tytulu(kontekst, date(2026, 12, 31), "9999", "0", "0")
    assert blad.value.kod == "rdzen.kod_tytulu_nieznany"


def test_t06_cyfra_spoza_wykazu_daje_odmowe_dodatku() -> None:
    kontekst = _kontekst()

    with pytest.raises(Odmowa) as blad_prawa:
        pelny_kod_tytulu(kontekst, date(2026, 12, 31), "0510", "3", "0")
    assert blad_prawa.value.kod == "rdzen.kod_tytulu_dodatek"
    assert blad_prawa.value.pole == "prawo"

    with pytest.raises(Odmowa) as blad_niepelnosprawnosci:
        pelny_kod_tytulu(kontekst, date(2026, 12, 31), "0510", "1", "5")
    assert blad_niepelnosprawnosci.value.kod == "rdzen.kod_tytulu_dodatek"
    assert blad_niepelnosprawnosci.value.pole == "niepelnosprawnosc"


@pytest.mark.parametrize("kod", KODY_TYTULU)
def test_t07_kazdy_kod_tabeli_ma_niepusta_nazwe(kod: str) -> None:
    nazwa = nazwa_kodu_tytulu(_kontekst(), kod, date(2026, 12, 31))

    assert nazwa is not None
    assert nazwa != ""


def test_t08_wykazy_urzedow_400_i_379_kodow_a_mniejszy_w_wiekszym() -> None:
    pelny = urzedy(WykazUrzedow.PELNY)
    bez_wyspecjalizowanych = urzedy(WykazUrzedow.BEZ_WYSPECJALIZOWANYCH)

    assert len(pelny) == 400
    assert len(bez_wyspecjalizowanych) == 379
    assert {u.kod for u in bez_wyspecjalizowanych} <= {u.kod for u in pelny}


def test_t09_kod_tylko_z_pelnego_wykazu_dla_pit_36l_daje_odmowe() -> None:
    # 0271 jest w pełnym wykazie MF, a wariant ExWUS go nie ma.
    assert urzad_z_wykazu("0271", WykazUrzedow.PELNY).kod == "0271"
    with pytest.raises(Odmowa) as blad:
        urzad_z_wykazu("0271", WykazUrzedow.BEZ_WYSPECJALIZOWANYCH)
    assert blad.value.kod == "rdzen.urzad_nieznany"
    assert blad.value.pole == "kod"


def test_t10_wersja_od_9_01_2025_i_odmowa_dzien_wczesniej() -> None:
    kontekst = _kontekst()

    assert pelny_kod_tytulu(kontekst, date(2025, 1, 9), "0510", "0", "0") == "051000"
    with pytest.raises(Odmowa) as blad:
        pelny_kod_tytulu(kontekst, date(2025, 1, 8), "0510", "0", "0")
    assert blad.value.kod == "przepisy.brak_wartosci"


@pytest.mark.parametrize("kod", KODY_TYTULU)
def test_t11_nazwa_taka_sama_w_obu_wersjach(kod: str) -> None:
    kontekst = _kontekst()

    wersja_pierwsza = nazwa_kodu_tytulu(kontekst, kod, date(2025, 12, 31))
    wersja_druga = nazwa_kodu_tytulu(kontekst, kod, date(2026, 4, 30))

    assert wersja_pierwsza is not None
    assert wersja_pierwsza == wersja_druga
