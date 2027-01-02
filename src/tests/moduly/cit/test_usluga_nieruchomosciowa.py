"""Usługa zaliczki i informacji spółki nieruchomościowej na bazie z migracjami: przykłady NU-01 i NU-02.

Oczekiwane terminy i kwoty są przepisane z przykładów (`N09-cit-2z4.przyklady.md`, sekcja N09-2-10), bez poprawek.
Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.cit import usluga_podatki_szczegolne as usluga
from eliczydlo.moduly.cit.dane_podatki_szczegolne import (
    DodajZbycieUdzialow,
    RodzajZbywcy,
    ZapiszStatusNieruchomosciowy,
    ZbycieUdzialow,
)
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
PRZEPISY = wczytaj_przepisy()
ROK_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "nieruchomosciowa.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-nieruchomosciowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 3, 31, 12, 0, tzinfo=WARSZAWA)),
    )
    for rok in (2026, 2027):
        ksiegi_usluga.otworz_okres(
            kontekst,
            OtworzOkres(str(rok), date(rok, 1, 1), date(rok, 12, 31), RodzajOkresu.ZWYKLY, None, None),
        )
        usluga_rok.opisz_rok(
            kontekst,
            OpiszRok(
                rok=date(rok, 6, 1),
                rodzaj_roku=RodzajRoku.ZWYKLY,
                rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
                dzien_rozpoczecia=date(rok, 1, 1),
                numer_roku=rok - 2025,
            ),
        )
    return kontekst


def _zbycie_zagraniczne(k: Kontekst) -> None:
    # Jedna transakcja 15.01.2027: udział 5 %, dochód 100 000 zł, zbywca zagraniczny (PODMIOT).
    usluga.dodaj_zbycie_udzialow(
        k,
        DodajZbycieUdzialow(
            zbywca="Zbywca testowy",
            rodzaj_zbywcy=RodzajZbywcy.PODMIOT,
            zbywca_zagraniczny=True,
            transakcja=ZbycieUdzialow(date(2027, 1, 15), Decimal("0.05"), Decimal("100000"), None),
        ),
    )


def _wplac(k: Kontekst, kwota: Decimal, dzien: date) -> None:
    with transakcja(k.conn):
        usluga_zapisy.zapisz_wplate(
            k,
            NowaWplata(rodzaj=RodzajWplaty.CIT_NIERUCHOMOSCIOWA, data=dzien, okres="2027-02", kwota=kwota),
        )


def test_nu_01_spolka_nieoznaczona_nie_ma_informacji(k: Kontekst) -> None:
    # Spółka bez oznaczenia jako nieruchomościowa: żadnego wiersza informacji za 2026.
    usluga.zapisz_status_nieruchomosciowy(
        k, ZapiszStatusNieruchomosciowy(rok=Okres.rok(2026), spolka_nieruchomosciowa=False),
    )
    informacje = [p for p in usluga.zobowiazania_szczegolne(k, ROK_2027) if p.klucz == "cit.informacja_nieruchomosciowa"]
    assert informacje == []


def test_nu_01_spolka_oznaczona_ma_jedna_informacje_z_terminem_2027_03_31(k: Kontekst) -> None:
    # Oznaczona spółka: jeden wiersz informacji za 2026 z terminem 31.03.2027 (NI-06).
    usluga.zapisz_status_nieruchomosciowy(
        k, ZapiszStatusNieruchomosciowy(rok=Okres.rok(2026), spolka_nieruchomosciowa=True),
    )
    informacje = [p for p in usluga.zobowiazania_szczegolne(k, ROK_2027) if p.klucz == "cit.informacja_nieruchomosciowa"]
    assert len(informacje) == 1
    assert informacje[0].termin.dzien == date(2027, 3, 31)
    assert informacje[0].kwota is None


def test_nu_02_zaliczka_i_wplata_19000_zalatwia_zobowiazanie(k: Kontekst) -> None:
    # Zaliczka NI-01: 19 000 zł, termin 22.02.2027 (20.02 to sobota). Wpłata 19 000 zł 19.02.2027 zamyka ją.
    _zbycie_zagraniczne(k)
    _wplac(k, Decimal("19000"), date(2027, 2, 19))
    zaliczki = [p for p in usluga.zobowiazania_szczegolne(k, ROK_2027) if p.klucz == "cit.zaliczka_nieruchomosciowa"]
    assert len(zaliczki) == 1
    zaliczka = zaliczki[0]
    assert zaliczka.kwota == Decimal("19000")
    assert zaliczka.zostalo == Decimal("0")
    assert zaliczka.zalatwiono == date(2027, 2, 19)


def test_nu_02_bez_wplaty_zaliczka_zostaje_do_zaplaty(k: Kontekst) -> None:
    # Ta sama zaliczka bez wpłaty: zostaje cała kwota 19 000 zł i nic nie jest załatwione.
    _zbycie_zagraniczne(k)
    zaliczki = [p for p in usluga.zobowiazania_szczegolne(k, ROK_2027) if p.klucz == "cit.zaliczka_nieruchomosciowa"]
    assert len(zaliczki) == 1
    assert zaliczki[0].zostalo == Decimal("19000")
    assert zaliczki[0].zalatwiono is None
