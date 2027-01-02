"""Zbiorcza deklaracja PCC za miesiąc: reguła i usługa. Oczekiwane wartości są z przykładów `przyklady/pcc/zbiorcza`.

Zegar usługi stoi na 30.04.2027, czyli po czynnościach z marca, a wartości z opisu liczy się ręcznie.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc.dane import (
    CofnijZbiorcza,
    CzynnoscMiesiaca,
    DaneZbiorczej,
    Rodzaj,
    WybierzZbiorcza,
    WycofajCzynnosc,
    WynikCzynnosci,
    ZapiszCzynnosc,
)
from eliczydlo.moduly.pcc.reguly import ZBIORCZA
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy
from tests.moduly.pcc_przepisy import PrzepisyPcc

WARSZAWA = ZoneInfo("Europe/Warsaw")
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
KONIEC_MARCA = date(2027, 3, 31)


def _dane(*czynnosci: tuple[int, date, str]) -> DaneZbiorczej:
    return DaneZbiorczej(
        tuple(CzynnoscMiesiaca(numer, dzien, Decimal(podatek)) for numer, dzien, podatek in czynnosci)
    )


def _licz(dane: DaneZbiorczej) -> Obliczenie:
    return policz(ZBIORCZA, dane, cechy=JDG, na_dzien=KONIEC_MARCA, przepisy=PrzepisyPcc())


# Zakupy 4000, 5000 i 6000 zł, czyli 80, 100 i 120 zł, w marcu 2027.
PIERWSZY_1_03 = (1, date(2027, 3, 1), "80.00")
SRODKOWY_5_03 = (2, date(2027, 3, 5), "100.00")
OSTATNI_10_03 = (3, date(2027, 3, 10), "120.00")


def test_przyklad_1_trzy_zakupy_daja_300_zl_do_7_kwietnia() -> None:
    obliczenie = _licz(_dane(PIERWSZY_1_03, SRODKOWY_5_03, OSTATNI_10_03))
    assert obliczenie.kwota("podatek_razem").wartosc == Decimal("300.00")
    assert obliczenie.ustalenie("pcc.termin_zbiorczy").wartosc == date(2027, 4, 7)
    assert obliczenie.ustalenie("pcc.termin_zbiorczy.ustawowy").wartosc == date(2027, 4, 7)


def test_przyklad_2_ostatni_dzien_okna_15_03_jeszcze_przechodzi() -> None:
    obliczenie = _licz(_dane(PIERWSZY_1_03, SRODKOWY_5_03, (3, date(2027, 3, 15), "120.00")))
    assert obliczenie.kwota("podatek_razem").wartosc == Decimal("300.00")
    assert obliczenie.ustalenie("pcc.termin_zbiorczy").wartosc == date(2027, 4, 7)


def test_przyklad_3_ostatnia_16_03_po_14_dniach_odmawia_za_dlugo() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(PIERWSZY_1_03, SRODKOWY_5_03, (3, date(2027, 3, 16), "120.00")))
    assert blad.value.kod == "pcc.zbiorcza_za_dlugo"
    assert blad.value.pole is None


def test_przyklad_4_dwie_czynnosci_odmawiaja_za_malo() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(PIERWSZY_1_03, SRODKOWY_5_03))
    assert blad.value.kod == "pcc.zbiorcza_za_malo"
    assert blad.value.pole is None


def test_przyklad_5_po_wycofaniu_srodkowej_zostaja_dwie_i_odmowa_za_malo() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(PIERWSZY_1_03, OSTATNI_10_03))
    assert blad.value.kod == "pcc.zbiorcza_za_malo"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zbiorcza.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    zegar = Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PrzepisyPcc(), zegar=zegar)


def _zapis(k: Kontekst, dzien: date, wartosc: str) -> WynikCzynnosci:
    return usluga.zapisz_czynnosc(k, ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, dzien, Decimal(wartosc)))


def _trzy_zakupy(k: Kontekst) -> tuple[int, int, int]:
    pierwszy = _zapis(k, date(2027, 3, 1), "4000.00").czynnosc.id
    srodkowy = _zapis(k, date(2027, 3, 5), "5000.00").czynnosc.id
    ostatni = _zapis(k, date(2027, 3, 10), "6000.00").czynnosc.id
    return pierwszy, srodkowy, ostatni


def test_usluga_trzy_zakupy_daja_jedna_pozycje_300_zl_do_7_kwietnia(k: Kontekst) -> None:
    _trzy_zakupy(k)
    wynik = usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    assert wynik.obliczenie.kwota("podatek_razem").wartosc == Decimal("300.00")
    # Termin 7.04 wypada w kwietniu, więc w marcu pozycji nie ma.
    assert usluga.zobowiazania(k, Okres.miesiac(2027, 3)) == ()
    zobowiazania = usluga.zobowiazania(k, Okres.miesiac(2027, 4))
    assert len(zobowiazania) == 1
    zobowiazanie = zobowiazania[0]
    assert zobowiazanie.kwota == Decimal("300")
    assert zobowiazanie.termin.dzien == date(2027, 4, 7)
    assert zobowiazanie.encja == "pcc_deklaracja_zbiorcza"
    assert zobowiazanie.encja_id == "2027-03"
    # Bez wpłat i bez deklaracji cała suma podatków zostaje do zapłaty.
    assert zobowiazanie.zostalo == Decimal("300")
    assert zobowiazanie.zalatwiono is None


def test_grudniowa_zbiorcza_ma_termin_w_styczniu(k: Kontekst) -> None:
    _zapis(k, date(2026, 12, 1), "4000.00")
    _zapis(k, date(2026, 12, 5), "5000.00")
    _zapis(k, date(2026, 12, 10), "6000.00")
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2026, 12))
    assert usluga.zobowiazania(k, Okres.miesiac(2026, 12)) == ()
    [zobowiazanie] = usluga.zobowiazania(k, Okres.miesiac(2027, 1))
    assert zobowiazanie.kwota == Decimal("300")
    assert zobowiazanie.termin.dzien == date(2027, 1, 7)
    assert zobowiazanie.encja_id == "2026-12"


def test_wycofana_srodkowa_daje_dwie_pozycje_w_dwoch_terminach(k: Kontekst) -> None:
    _pierwszy, srodkowy, _ostatni = _trzy_zakupy(k)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    usluga.wycofaj_czynnosc(k, WycofajCzynnosc(srodkowy, "pomyłka w kwocie"))
    zobowiazania = usluga.zobowiazania(k, Okres.miesiac(2027, 3))
    assert len(zobowiazania) == 2
    pary = {(zobowiazanie.kwota, zobowiazanie.termin.dzien) for zobowiazanie in zobowiazania}
    assert pary == {(Decimal("80.00"), date(2027, 3, 15)), (Decimal("120.00"), date(2027, 3, 24))}


def test_podglad_pokazuje_wynik_bez_zapisu(k: Kontekst) -> None:
    _trzy_zakupy(k)
    podglad = usluga.podglad_wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    assert [czynnosc.dzien for czynnosc in podglad.czynnosci] == [
        date(2027, 3, 1),
        date(2027, 3, 5),
        date(2027, 3, 10),
    ]
    assert podglad.obliczenie.kwota("podatek_razem").wartosc == Decimal("300.00")
    # Podgląd niczego nie zapisuje, więc zobowiązania dalej są trzema osobnymi pozycjami.
    assert len(usluga.zobowiazania(k, Okres.miesiac(2027, 3))) == 3


def test_dwie_czynnosci_nie_daja_zbiorczej_i_zostaja_osobno(k: Kontekst) -> None:
    _zapis(k, date(2027, 3, 1), "4000.00")
    _zapis(k, date(2027, 3, 5), "5000.00")
    with pytest.raises(Odmowa) as blad:
        usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    assert blad.value.kod == "pcc.zbiorcza_za_malo"
    zobowiazania = usluga.zobowiazania(k, Okres.miesiac(2027, 3))
    assert {zobowiazanie.termin.dzien for zobowiazanie in zobowiazania} == {date(2027, 3, 15), date(2027, 3, 19)}


def test_cofniecie_wraca_do_osobnych_pozycji_i_drugi_wybor_jest_odmowa(
    k: Kontekst, conn: sqlite3.Connection
) -> None:
    _trzy_zakupy(k)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    with pytest.raises(Odmowa) as juz:
        usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    assert juz.value.kod == "pcc.zbiorcza_juz_wybrana"

    usluga.cofnij_zbiorcza(k, CofnijZbiorcza(2027, 3, "zmiana planu"))
    with pytest.raises(Odmowa) as nie_wybrana:
        usluga.cofnij_zbiorcza(k, CofnijZbiorcza(2027, 3, "jeszcze raz"))
    assert nie_wybrana.value.kod == "pcc.zbiorcza_nie_wybrana"

    zobowiazania = usluga.zobowiazania(k, Okres.miesiac(2027, 3))
    assert sorted(zobowiazanie.termin.dzien for zobowiazanie in zobowiazania) == [
        date(2027, 3, 15),
        date(2027, 3, 19),
        date(2027, 3, 24),
    ]
    operacje = [
        wpis.operacja
        for wpis in wpisy_polecenia(conn, ID_POLECENIA_TESTOWY)
        if wpis.operacja.startswith("pcc.zbiorcza")
    ]
    assert operacje == ["pcc.zbiorcza_wybierz", "pcc.zbiorcza_cofnij"]


def test_cofniecie_bez_powodu_jest_odmowa(k: Kontekst) -> None:
    _trzy_zakupy(k)
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_zbiorcza(k, CofnijZbiorcza(2027, 3, "  "))
    assert blad.value.kod == "pcc.brak_powodu_wycofania"
