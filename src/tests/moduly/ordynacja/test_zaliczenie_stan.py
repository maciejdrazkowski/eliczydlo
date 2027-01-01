"""Przykłady 3-20 do 3-26 (stan długu po wpłatach), usługi zaliczenia i operacje N11-1-3.

Oczekiwane kwoty są przepisane z przykładów, a nie wyliczone kodem. Odsetki z N11-1-1 liczą się na przepisach
testowych ze stopą 10,5 % od 5.03.2026, jak w przykładach. Tam, gdzie przykład nie podaje dnia `na`, test podaje
dzień i zaznacza to w opisie testu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja.dane_odsetki import OkresBezOdsetek, PowodBezOdsetek
from eliczydlo.moduly.ordynacja.dane_zaliczenie import (
    DaneFormyZaplaty,
    DaneZaliczenia,
    Dlug,
    KanalZaplaty,
    PodatekWplaty,
    WplataNaDlug,
)
from eliczydlo.moduly.ordynacja.operacje_zaliczenie import OPERACJE_ZALICZENIA
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import forma_zaplaty, stan_dlugu, zalicz_wplate
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.ordynacja.przepisy_odsetki import PrzepisyOdsetek

TERMIN = date(2026, 3, 31)
KWOTA = Decimal("10000")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zaliczenie.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    # Firma testowa to JDG z KPiR od 1.01.2026, a przykłady są w 2026 roku.
    return replace(kontekst_testowy(conn), przepisy=PrzepisyOdsetek())


def _wplata(dzien: date, kwota: str) -> WplataNaDlug:
    return WplataNaDlug(dzien=dzien, kwota=Decimal(kwota))


# 3-20: 10 000 z terminem 31.03, wpłata 5 000 dnia 30.04, stan na 30.04. Odsetki 86 z 86,30, wpłata rozdziela się
# na należność 4 957,37 i odsetki 42,63.
def test_przyklad_3_20_wplata_dzieli_sie_na_naleznosc_i_odsetki(k: Kontekst) -> None:
    stan = stan_dlugu(k, KWOTA, TERMIN, (_wplata(date(2026, 4, 30), "5000"),), date(2026, 4, 30))
    assert stan.pozostalo == Decimal("5042.63")
    assert stan.odsetki == Decimal("43.37")
    assert stan.zaplacono_odsetek == Decimal("42.63")


# 3-21: cała kwota wpłacona w dniu terminu, więc nie ma zwłoki ani odsetek. Stan na 30.04, bo przykład go nie podaje.
def test_przyklad_3_21_wplata_w_terminie_zamyka_dlug(k: Kontekst) -> None:
    stan = stan_dlugu(k, KWOTA, TERMIN, (_wplata(TERMIN, "10000"),), date(2026, 4, 30))
    assert stan.pozostalo == Decimal("0")
    assert stan.odsetki == Decimal("0")
    assert stan.zaplacono_odsetek == Decimal("0")


# 3-22: wpłata i storno tego samego dnia dają sumę zero, więc jak bez wpłaty. Stan na 30.04, bo przykład go nie podaje.
# Bez wpłaty to 10 000 × 30 × 10,5 % ÷ 365 = 86,30, czyli 86.
def test_przyklad_3_22_wplata_i_storno_tego_samego_dnia_jak_bez_wplaty(k: Kontekst) -> None:
    dzien = date(2026, 4, 15)
    stan = stan_dlugu(
        k,
        KWOTA,
        TERMIN,
        (_wplata(dzien, "5000"), _wplata(dzien, "-5000")),
        date(2026, 4, 30),
    )
    assert stan.pozostalo == Decimal("10000")
    assert stan.odsetki == Decimal("86")
    assert stan.zaplacono_odsetek == Decimal("0")


# 3-23: ten sam dług i wpłata co w 3-20, stan na 30.05. Nowe odsetki 43,519 dodane do 86,301 to 129,820, czyli 130,
# a po odjęciu 42,63 zostaje 87,37.
def test_przyklad_3_23_odsetki_po_wplacie_do_nastepnego_dnia(k: Kontekst) -> None:
    stan = stan_dlugu(k, KWOTA, TERMIN, (_wplata(date(2026, 4, 30), "5000"),), date(2026, 5, 30))
    assert stan.pozostalo == Decimal("5042.63")
    assert stan.odsetki == Decimal("87.37")
    assert stan.zaplacono_odsetek == Decimal("42.63")


# 3-24: bez wpłat, okres bez odsetek 11.04 do 20.04 skraca zwłokę do 20 dni, czyli 57,534 i 58.
def test_przyklad_3_24_okres_bez_odsetek_skraca_zwloke(k: Kontekst) -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 4, 11), date(2026, 4, 20)), PowodBezOdsetek.ODWOLANIE),)
    stan = stan_dlugu(k, KWOTA, TERMIN, (), date(2026, 4, 30), bez_odsetek=bez)
    assert stan.pozostalo == Decimal("10000")
    assert stan.odsetki == Decimal("58")
    assert stan.zaplacono_odsetek == Decimal("0")


# 3-25: stan z 3-23 i okres bez odsetek 21.04 do 10.05, który wchodzi w obie części zwłoki. W pierwszej części 20 dni,
# w drugiej też 20, bo 1.05 do 10.05 jest bez odsetek. Odsetki 86 − 28,83 = 57,17.
def test_przyklad_3_25_okres_bez_odsetek_na_granicy_wplaty(k: Kontekst) -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 4, 21), date(2026, 5, 10)), PowodBezOdsetek.ODWOLANIE),)
    stan = stan_dlugu(
        k,
        KWOTA,
        TERMIN,
        (_wplata(date(2026, 4, 30), "5000"),),
        date(2026, 5, 30),
        bez_odsetek=bez,
    )
    assert stan.pozostalo == Decimal("5028.83")
    assert stan.odsetki == Decimal("57.17")
    assert stan.zaplacono_odsetek == Decimal("28.83")


# 3-26: okres bez odsetek od 31.03, czyli dnia terminu, to jeszcze nie zwłoka, więc to odmowa.
def test_przyklad_3_26_okres_bez_odsetek_przed_zwloka_jest_odmowa(k: Kontekst) -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 3, 31), date(2026, 4, 20)), PowodBezOdsetek.ODWOLANIE),)
    with pytest.raises(Odmowa) as blad:
        stan_dlugu(k, KWOTA, TERMIN, (), date(2026, 4, 30), bez_odsetek=bez)
    assert blad.value.kod == "ordynacja.okres_bez_odsetek_poza"


def test_storno_wieksze_niz_wplata_dnia_jest_odmowa(k: Kontekst) -> None:
    # Ujemna suma dnia to błąd wpisu, więc stan długu go nie przyjmuje.
    with pytest.raises(Odmowa) as blad:
        stan_dlugu(k, KWOTA, TERMIN, (_wplata(date(2026, 4, 15), "-5"),), date(2026, 4, 30))
    assert blad.value.kod == "ordynacja.wplata_niedodatnia"


def test_usluga_zalicz_wplate_oddaje_dlugi_i_nadwyzke(k: Kontekst) -> None:
    # Przykład 3-05 przez usługę: wskazany VAT bierze 1 000, a 200 idzie na PIT.
    a = Dlug("A", PodatekWplaty.VAT, date(2026, 2, 25), Decimal("1000"), Decimal("0"))
    b = Dlug("B", PodatekWplaty.PIT, date(2026, 1, 20), Decimal("500"), Decimal("0"))
    wynik = zalicz_wplate(
        k,
        DaneZaliczenia(
            wplata=Decimal("1200"),
            dzien=date(2026, 4, 1),
            wskazany_podatek=PodatekWplaty.VAT,
            koszty_upomnienia=Decimal("0"),
            dlugi=(a, b),
        ),
    )
    assert [(dlug.id, dlug.na_naleznosc, dlug.na_odsetki) for dlug in wynik.dlugi] == [
        ("A", Decimal("1000"), Decimal("0")),
        ("B", Decimal("200"), Decimal("0")),
    ]
    assert wynik.na_koszty == Decimal("0")
    assert wynik.nadwyzka == Decimal("0")


def test_usluga_forma_zaplaty_dla_ewidencji_ryczaltu_jest_dozwolona(k: Kontekst) -> None:
    # F-02 przez usługę: firma z ewidencją ryczałtu, gotówka bez statusu mikroprzedsiębiorcy.
    cechy = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
    ewidencja = replace(k.firma, okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),))
    o = forma_zaplaty(
        replace(k, firma=ewidencja),
        DaneFormyZaplaty(
            kanal=KanalZaplaty.GOTOWKA,
            mikroprzedsiebiorca=False,
            oplata_skarbowa=False,
            zwiazany_z_dzialalnoscia=True,
        ),
        date(2026, 4, 1),
    )
    assert o.ustalenie("dozwolona").wartosc is True


def test_operacje_zaliczenia_sa_odczytami() -> None:
    skutki = {operacja.klucz: operacja.skutek for operacja in OPERACJE_ZALICZENIA}
    assert skutki == {"ordynacja.zaliczenie": Skutek.ODCZYT, "ordynacja.forma_zaplaty": Skutek.ODCZYT}
