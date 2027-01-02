"""Zmiana zasady kursu do VAT zapisana w ustawieniach rdzenia (art. 31a ust. 2b i 2c ustawy o VAT).

Kolejność kroków jest ważna, bo każdy zapis zmienia historię zasady, na której opiera się następny wybór.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import usluga_kurs
from eliczydlo.moduly.vat.baza_kurs import byla_dochodowa, zasada_na
from eliczydlo.moduly.vat.dane_kurs import ZasadaKursu, ZmienionaZasada, ZmienZasadeKursu
from eliczydlo.moduly.vat.operacje import OPERACJE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NBP = ZasadaKursu.NBP
DOCHODOWA = ZasadaKursu.PODATEK_DOCHODOWY


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    # Atrapa przepisów nie zna faktu kursu, więc reguła dostaje przepisy z danych programu.
    yield replace(kontekst_testowy(conn), przepisy=wczytaj())
    conn.close()


def test_przyklady_zmiany_zasady_zapisuja_sie_w_kolejnosci(k: Kontekst) -> None:
    # Wybór zasady dochodowej działa od pierwszego dnia miesiąca wyboru i nie wiąże wstecz.
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2027, 2, 10))) == ZmienionaZasada(
        DOCHODOWA, date(2027, 2, 1), None,
    )
    assert zasada_na(k.conn, date(2027, 2, 10)) == (DOCHODOWA, date(2027, 2, 1))

    # Rezygnacja 31.12.2027 dałaby zasadę od 1.01.2028, a dwanaście miesięcy wiązania trwa do 1.02.2028.
    with pytest.raises(Odmowa) as blad:
        usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(NBP, date(2027, 12, 31)))
    assert blad.value.kod == "vat.kurs_zasada_wiaze"
    assert blad.value.co_dalej == "Zmień zasadę od dnia 1.02.2028."
    assert zasada_na(k.conn, date(2027, 12, 31)) == (DOCHODOWA, date(2027, 2, 1))

    # Rezygnacja 1.01.2028 działa od 1.02.2028, czyli po dwunastu miesiącach od 1.02.2027.
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(NBP, date(2028, 1, 1))) == ZmienionaZasada(
        NBP, date(2028, 2, 1), date(2028, 2, 1),
    )
    assert zasada_na(k.conn, date(2028, 2, 1)) == (NBP, date(2028, 2, 1))
    assert byla_dochodowa(k.conn, date(2028, 2, 1))

    # Ponowny wybór 31.01.2029 odmawia, bo przed 1.02.2029 zasada NBP jeszcze wiąże.
    with pytest.raises(Odmowa) as blad:
        usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2029, 1, 31)))
    assert blad.value.kod == "vat.kurs_zasada_wiaze"
    assert blad.value.co_dalej == "Zmień zasadę od dnia 1.02.2029."
    assert zasada_na(k.conn, date(2029, 1, 31)) == (NBP, date(2028, 2, 1))

    # Wybór 1.02.2029 spełnia wiązanie i zapisuje się od tego dnia.
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2029, 2, 1))) == ZmienionaZasada(
        DOCHODOWA, date(2029, 2, 1), date(2029, 2, 1),
    )
    assert zasada_na(k.conn, date(2029, 2, 1)) == (DOCHODOWA, date(2029, 2, 1))


def test_operacja_zmiany_zasady_ma_cofniecie_i_dzien_wniosku() -> None:
    operacja = next(op for op in OPERACJE if op.klucz == "vat.kurs_zasada_zmien")
    assert operacja.cofniecie == (
        "Wybierz poprzednią zasadę. Zasady podatku dochodowego wiążą co najmniej 12 miesięcy."
    )
    assert operacja.dzien is not None
    assert operacja.dzien(ZmienZasadeKursu(NBP, date(2027, 12, 31))) == date(2027, 12, 31)
