"""Pole `rodzaj` formularza PCC pokazuje tylko rodzaje, które zapis przyjmie dla formy firmy.

Filtr siedzi w wiringu pola `rodzaj` w `operacje.OPERACJE`. Zapis odmówiłby i tak, więc bez tego testu
usunięcie albo odwrócenie filtra nie zaczerwieni żadnego testu, a formularz pokaże rodzaj, którego nie da się
zapisać.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.pcc import operacje as pcc_operacje
from eliczydlo.moduly.pcc.dane import Rodzaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
DZIEN = date(2026, 11, 10)

SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
OPCJE_JDG = frozenset(
    {
        Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ.name,
        Rodzaj.POZYCZKA_ZACIAGNIETA.name,
        Rodzaj.POZYCZKA_UDZIELONA.name,
        Rodzaj.POZYCZKA_UJAWNIONA.name,
    }
)
WSZYSTKIE_RODZAJE = frozenset(rodzaj.name for rodzaj in Rodzaj)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "pcc.sqlite")
    zegar = Zegar(datetime(2026, 11, 10, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), zegar=zegar)
    conn.close()


def _firma_spolki(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),))
    return replace(k, firma=firma)


def _opcje_rodzaju(k: Kontekst) -> frozenset[str]:
    [operacja] = [o for o in pcc_operacje.OPERACJE if o.klucz == "pcc.czynnosc_zapisz"]
    [pole] = [p for p in operacja.pola if p.nazwa == "rodzaj"]
    assert pole.wybory is not None
    return frozenset(nazwa for nazwa, _ in pole.wybory(k, DZIEN))


def test_jdg_nie_dostaje_umowy_ani_zmiany_spolki(k: Kontekst) -> None:
    assert _opcje_rodzaju(k) == OPCJE_JDG


def test_spolka_cywilna_dostaje_wszystkie_rodzaje(k: Kontekst) -> None:
    assert _opcje_rodzaju(_firma_spolki(k, SPOLKA_CYWILNA)) == WSZYSTKIE_RODZAJE


def test_spolka_zoo_dostaje_wszystkie_rodzaje(k: Kontekst) -> None:
    assert _opcje_rodzaju(_firma_spolki(k, SPOLKA_ZOO)) == WSZYSTKIE_RODZAJE
