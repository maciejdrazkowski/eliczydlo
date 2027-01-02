"""Usługa zwrotu nadpłaty: liczy termin na podstawie kontekstu firmy i nie zapisuje niczego w bazie."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja.dane_nadplata import DaneZwrotu, SposobZlozenia
from eliczydlo.moduly.ordynacja.usluga_zwrot import zwrot_nadplaty
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "nadplata.sqlite")
    yield polaczenie
    polaczenie.close()


def test_zwrot_nadplaty_liczy_termin_bez_zapisu(conn: sqlite3.Connection) -> None:
    k = replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    dane = DaneZwrotu(
        date(2027, 3, 1), date(2027, 3, 1), SposobZlozenia.ELEKTRONICZNIE, False, date(2027, 4, 30)
    )
    zmiany_przed = conn.total_changes
    wynik = zwrot_nadplaty(k, dane)
    termin = wynik.termin("termin_zwrotu")
    assert termin is not None
    assert termin.dzien == date(2027, 4, 15)
    assert conn.total_changes == zmiany_przed


def test_korekta_po_terminie_odmowa_przechodzi_do_wolajacego(conn: sqlite3.Connection) -> None:
    k = replace(kontekst_testowy(conn), przepisy=PRZEPISY)
    dane = DaneZwrotu(
        date(2027, 5, 1), date(2027, 5, 1), SposobZlozenia.ELEKTRONICZNIE, True, date(2027, 4, 30)
    )
    with pytest.raises(Odmowa) as blad:
        zwrot_nadplaty(k, dane)
    assert blad.value.kod == "ordynacja.zwrot_korekty_po_terminie"
