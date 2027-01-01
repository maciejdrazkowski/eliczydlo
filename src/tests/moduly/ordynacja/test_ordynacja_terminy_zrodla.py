"""Klucze obowiązków prawdziwych źródeł spisu muszą być w spisie kluczy terminów, a każdy ma właściciela."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.moduly.ordynacja import usluga_terminy
from eliczydlo.moduly.ordynacja.dane_terminy import PokazTerminy
from eliczydlo.moduly.ordynacja.klucze_terminow import KLUCZE_TERMINOW
from eliczydlo.moduly.pcc import usluga as pcc_usluga
from eliczydlo.moduly.pcc.dane import Rodzaj, ZapiszCzynnosc
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.pcc_przepisy import PrzepisyPcc

WARSZAWA = ZoneInfo("Europe/Warsaw")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "terminy_zrodla.sqlite")
    yield polaczenie
    polaczenie.close()


def _spoza_spisu(klucze: set[str]) -> set[str]:
    return klucze - {klucz for klucz, _ in KLUCZE_TERMINOW}


def test_klucze_prawdziwych_zrodel_sa_w_spisie(conn: sqlite3.Connection) -> None:
    zegar = Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA))
    k = replace(
        kontekst_testowy(conn),
        przepisy=PrzepisyPcc(),
        zegar=zegar,
        zrodla_zobowiazan=spis.zrodla_zobowiazan(),
    )
    pcc_usluga.zapisz_czynnosc(k, ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, date(2027, 3, 1), Decimal("4000.00")))
    wynik = usluga_terminy.terminy(k, PokazTerminy(okres=Okres.rok(2027), zalegle=True))
    klucze = {wiersz.zobowiazanie.klucz for wiersz in wynik.wiersze}
    # Sprawdzamy, że prawdziwe źródło coś oddało, bo pusty zbiór przeszedłby test zgodności bez znaczenia.
    assert "pcc.zaplata" in klucze
    assert _spoza_spisu(klucze) == set()


def test_klucze_spisu_sa_unikalne_i_maja_krok_wlasciciela() -> None:
    klucze = [klucz for klucz, _ in KLUCZE_TERMINOW]
    assert len(klucze) == len(set(klucze))
    assert all(krok.strip() for _, krok in KLUCZE_TERMINOW)


def test_klucz_spoza_spisu_jest_wykrywany() -> None:
    assert _spoza_spisu({"vat.wplata", "vat.nieznany"}) == {"vat.nieznany"}


def test_kazde_zrodlo_spisu_ma_nazwe_dzialu() -> None:
    dzialy = {modul for modul, _ in usluga_terminy.NAZWY_DZIALOW}
    assert {zrodlo.modul for zrodlo in spis.zrodla_zobowiazan()} <= dzialy
