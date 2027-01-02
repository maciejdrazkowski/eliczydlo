"""Zapis i cofnięcie dochodu z zagranicy ryczałtu (N02-2-3): cztery wiersze wpisu w tabelach rdzenia.

Wartości są z przykładu G3, zapisane w bazie testowej. Cofnięcie usuwa wszystkie cztery wiersze razem.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.usluga_zapisy import kwota_wpisana, oswiadczenie
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_zagranica import CofnijZagranice, MetodaZagraniczna, ZapiszZagranice
from eliczydlo.moduly.ryczalt.usluga_zagranica import cofnij_zagranice, zapisz_zagranice
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

KOD = "DE.ODLICZENIE.D"
ROK = Okres(date(2026, 1, 1), date(2026, 12, 31))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _zapis(rok: int = 2026) -> ZapiszZagranice:
    return ZapiszZagranice(
        rok=rok,
        wspolnik_id=None,
        kraj="DE",
        metoda=MetodaZagraniczna.ODLICZENIE,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        przychod=Decimal("30000"),
        punkt4=Decimal("0"),
        podatek_zaplacony=Decimal("2000"),
        raj=False,
        punkt4_powiazany=None,
    )


def test_zapis_wpisuje_odpowiedzi_i_trzy_kwoty(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_zagranice(k, _zapis())
    assert kwota_wpisana(k, "ryczalt.zagr_przychod", KOD, ROK) == Decimal("30000")
    assert kwota_wpisana(k, "ryczalt.zagr_punkt4", KOD, ROK) == Decimal("0")
    assert kwota_wpisana(k, "ryczalt.zagr_podatek", KOD, ROK) == Decimal("2000")
    assert oswiadczenie(k, "ryczalt.zagranica", KOD, ROK) is not None


def test_zapis_drugi_raz_tego_samego_kraju_i_zrodla_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_zagranice(k, _zapis())
    with pytest.raises(Odmowa) as blad:
        zapisz_zagranice(k, _zapis())
    assert blad.value.kod == "ryczalt.zagranica_zapisana"


# R081 W1: ten sam kraj i źródło pod drugą metodą to druga część ulgi tego kraju. Odmowa idzie przed zapisem,
# więc w bazie nie ma wpisu pod drugą metodą.
def test_ten_sam_kraj_pod_druga_metoda_odmawia_bez_zapisu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_zagranice(k, _zapis())
    with pytest.raises(Odmowa) as blad:
        zapisz_zagranice(k, replace(_zapis(), metoda=MetodaZagraniczna.WYLACZENIE))
    assert blad.value.kod == "ryczalt.zagranica_zapisana"
    assert oswiadczenie(k, "ryczalt.zagranica", "DE.WYLACZENIE.D", ROK) is None
    assert oswiadczenie(k, "ryczalt.zagranica", KOD, ROK) is not None


# R081 W1: kod kraju to dwie wielkie litery, bo kod wpisu i reguła rozliczają kraje po nim.
@pytest.mark.parametrize("kraj", ["de", "DEU", "D", "D3"])
def test_kod_kraju_spoza_dwoch_wielkich_liter_odmawia(conn: sqlite3.Connection, kraj: str) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        zapisz_zagranice(k, replace(_zapis(), kraj=kraj))
    assert blad.value.kod == "ryczalt.zagranica_kraj"
    assert blad.value.pole == "kraj"
    assert oswiadczenie(k, "ryczalt.zagranica", f"{kraj}.ODLICZENIE.D", ROK) is None


def test_cofnij_usuwa_wszystkie_cztery_wiersze(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_zagranice(k, _zapis())
    cofnij_zagranice(k, CofnijZagranice(rok=2026, wspolnik_id=None, kod=KOD, powod="Pomyłka w kraju."))
    assert kwota_wpisana(k, "ryczalt.zagr_przychod", KOD, ROK) is None
    assert kwota_wpisana(k, "ryczalt.zagr_punkt4", KOD, ROK) is None
    assert kwota_wpisana(k, "ryczalt.zagr_podatek", KOD, ROK) is None
    assert oswiadczenie(k, "ryczalt.zagranica", KOD, ROK) is None


def test_po_cofnieciu_mozna_zapisac_ponownie(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zapisz_zagranice(k, _zapis())
    cofnij_zagranice(k, CofnijZagranice(rok=2026, wspolnik_id=None, kod=KOD, powod="Pomyłka w kwocie."))
    zapisz_zagranice(k, _zapis())
    assert kwota_wpisana(k, "ryczalt.zagr_podatek", KOD, ROK) == Decimal("2000")


def test_cofnij_brak_wpisu_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        cofnij_zagranice(k, CofnijZagranice(rok=2026, wspolnik_id=None, kod=KOD, powod="Nic nie ma."))
    assert blad.value.kod == "ryczalt.zagranica_brak_wpisu"
