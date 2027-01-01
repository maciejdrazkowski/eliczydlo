"""Zapis wyłączeń ze zwolnienia i przyczyny utraty (N04-1-2).

Oświadczenia w bazie, odmowa końca i nazwy kodów w operacji.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.vat import operacje_zwolnienie, usluga_zwolnienie
from eliczydlo.moduly.vat.dane import Przyczyna, Wylaczenie, ZapiszPrzyczyne, ZapiszWylaczenie
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def test_wylaczenie_z_kodem_zapisuje_oswiadczenie_do_konca_roku(k: Kontekst) -> None:
    zapisane = usluga_zwolnienie.zapisz_wylaczenie(k, ZapiszWylaczenie(Wylaczenie.CZESCI_45, date(2027, 4, 5), None))
    wpisy = rdzen_usluga_zapisy.oswiadczenia(k, "vat_wylaczenie", Okres(date(2027, 1, 1), date(2027, 12, 31)))
    assert [(w.id, w.kod, w.od, w.do, w.wartosc) for w in wpisy] == [
        (zapisane.id, "CZESCI_45", date(2027, 4, 5), date(2027, 12, 31), "CZESCI_45"),
    ]


def test_wylaczenie_bez_kodu_zapisuje_brak_na_caly_rok(k: Kontekst) -> None:
    usluga_zwolnienie.zapisz_wylaczenie(k, ZapiszWylaczenie(None, date(2027, 6, 1), None))
    wpisy = rdzen_usluga_zapisy.oswiadczenia(k, "vat_wylaczenie", Okres.rok(2027))
    assert [(w.kod, w.od, w.do) for w in wpisy] == [("BRAK", date(2027, 1, 1), date(2027, 12, 31))]


def test_wylaczenie_z_koncem_przed_poczatkiem_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zwolnienie.zapisz_wylaczenie(
            k, ZapiszWylaczenie(Wylaczenie.DORADZTWO, date(2027, 4, 5), date(2027, 4, 4))
        )
    assert blad.value.kod == "vat.wylaczenie_zly_koniec"
    assert blad.value.pole == "do"


def test_przyczyna_utraty_zapisuje_oswiadczenie_z_dniem_utraty(k: Kontekst) -> None:
    zapisane = usluga_zwolnienie.zapisz_przyczyne(k, ZapiszPrzyczyne(date(2027, 6, 14), Przyczyna.LIMIT))
    wpisy = rdzen_usluga_zapisy.oswiadczenia(k, "vat_przyczyna_utraty", Okres(date(2027, 6, 14), date(2027, 6, 14)))
    assert [(w.id, w.kod, w.od, w.do, w.wartosc) for w in wpisy] == [
        (zapisane.id, "UTRATA", date(2027, 6, 14), date(2027, 6, 14), "LIMIT"),
    ]


def test_nazwy_kodow_w_operacji_sa_jak_w_tabeli() -> None:
    operacja = operacje_zwolnienie.OPERACJE[0]
    pole = next(pole for pole in operacja.pola if pole.nazwa == "kod")
    nazwy = {kod.name: nazwa for kod, nazwa in pole.nazwy}
    tabela = wczytaj().tabela("vat.wylaczenia_zwolnienia", date(2027, 6, 1))
    assert nazwy == {wiersz.kod: wiersz.nazwa for wiersz in tabela.wiersze}
