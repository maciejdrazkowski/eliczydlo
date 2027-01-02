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
from eliczydlo.moduly.vat.baza_kurs import poczatek_po_dochodowej, zasada_na
from eliczydlo.moduly.vat.dane_kurs import ZasadaKursu, ZmienionaZasada, ZmienZasadeKursu
from eliczydlo.moduly.vat.operacje import OPERACJE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NBP = ZasadaKursu.NBP
EBC = ZasadaKursu.EBC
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
    assert poczatek_po_dochodowej(k.conn, date(2028, 2, 1)) == date(2028, 2, 1)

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


def test_zmiana_nbp_na_ebc_nie_przesuwa_terminu_po_rezygnacji(k: Kontekst) -> None:
    # Dochodowa od 1.01.2027, rezygnacja 15.02.2028 działa od 1.03.2028, więc 12 miesięcy wiąże do 28.02.2029 (ust. 2c).
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2027, 1, 10))) == ZmienionaZasada(
        DOCHODOWA, date(2027, 1, 1), None,
    )
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(NBP, date(2028, 2, 15))) == ZmienionaZasada(
        NBP, date(2028, 3, 1), date(2028, 1, 1),
    )
    # Zmiana NBP na EBC nie zaczyna nowego okresu wiążącego, więc termin z rezygnacji zostaje.
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(EBC, date(2028, 12, 1))) == ZmienionaZasada(
        EBC, date(2028, 12, 1), None,
    )
    # Wybór 10.02.2029 dałby zasadę od 1.02.2029, czyli przed końcem wiązania.
    with pytest.raises(Odmowa) as blad:
        usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2029, 2, 10)))
    assert blad.value.kod == "vat.kurs_zasada_wiaze"
    assert blad.value.co_dalej == "Zmień zasadę od dnia 1.03.2029."
    assert zasada_na(k.conn, date(2029, 2, 10)) == (EBC, date(2028, 12, 1))

    # Wybór 5.04.2029 jest po wiązaniu, więc działa od 1.04.2029.
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2029, 4, 5))) == ZmienionaZasada(
        DOCHODOWA, date(2029, 4, 1), date(2029, 3, 1),
    )


def test_ponowny_zapis_tej_samej_zasady_nie_zeruje_licznika(k: Kontekst) -> None:
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2027, 1, 10))) == ZmienionaZasada(
        DOCHODOWA, date(2027, 1, 1), None,
    )
    # Zasada już obowiązuje, więc wybór z 3.02.2028 jest odmową i nie otwiera nowego okna.
    with pytest.raises(Odmowa) as blad:
        usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(DOCHODOWA, date(2028, 2, 3)))
    assert blad.value.kod == "vat.kurs_zasada_bez_zmiany"
    assert zasada_na(k.conn, date(2028, 2, 3)) == (DOCHODOWA, date(2027, 1, 1))

    # Rezygnacja 1.03.2028 działa od 1.04.2028, a 12 miesięcy od stycznia 2027 r. minęło z końcem 2027 r.
    assert usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(NBP, date(2028, 3, 1))) == ZmienionaZasada(
        NBP, date(2028, 4, 1), date(2028, 1, 1),
    )
    # Ponowny zapis NBP po rezygnacji też nic nie zmienia.
    with pytest.raises(Odmowa) as blad:
        usluga_kurs.zmien_zasade_kursu(k, ZmienZasadeKursu(NBP, date(2028, 4, 10)))
    assert blad.value.kod == "vat.kurs_zasada_bez_zmiany"
    assert zasada_na(k.conn, date(2028, 4, 10)) == (NBP, date(2028, 4, 1))


def test_operacja_zmiany_zasady_ma_cofniecie_i_dzien_wniosku() -> None:
    operacja = next(op for op in OPERACJE if op.klucz == "vat.kurs_zasada_zmien")
    assert operacja.cofniecie == (
        "Wybierz poprzednią zasadę. Zasady podatku dochodowego wiążą co najmniej 12 miesięcy."
    )
    assert operacja.dzien is not None
    assert operacja.dzien(ZmienZasadeKursu(NBP, date(2027, 12, 31))) == date(2027, 12, 31)
