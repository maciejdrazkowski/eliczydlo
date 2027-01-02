"""Czynności w zawieszeniu i po końcu działalności: przykłady 001 do 013 reguły i CZ-01 do CZ-03 usługi.

Wartości oczekiwane są przepisane z tabeli przykładów, a nie liczone funkcjami testowanymi.
Daty czynności są podane w każdym przykładzie. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.baza_koniec import ustaw_zakonczenie
from eliczydlo.moduly.rdzen.dane_czynnosc import CzynnoscFirmy, DaneCzynnosci, SprawdzCzynnosc, StanDzialalnosci
from eliczydlo.moduly.rdzen.dane_dzialalnosc import Zatrudnienie, Zawies
from eliczydlo.moduly.rdzen.reguly_czynnosc import CZYNNOSC_W_ZAWIESZENIU
from eliczydlo.moduly.rdzen.usluga_czynnosc import sprawdz_czynnosc, stan_na_dzien
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import zawies
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
ROZPOCZECIE = date(2010, 1, 1)

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.ZWOLNIONY
)

PRZED = StanDzialalnosci.PRZED_ROZPOCZECIEM
DZIALA = StanDzialalnosci.DZIALA
ZAWIESZONA = StanDzialalnosci.ZAWIESZONA
ZAKONCZONA = StanDzialalnosci.ZAKONCZONA

BIEZACA = CzynnoscFirmy.BIEZACA_SPRZEDAZ
ZABEZPIECZENIE = CzynnoscFirmy.ZABEZPIECZENIE_ZRODLA
NALEZNOSC = CzynnoscFirmy.NALEZNOSC_SPRZED
ZOBOWIAZANIE = CzynnoscFirmy.ZOBOWIAZANIE_SPRZED
ZBYCIE = CzynnoscFirmy.ZBYCIE_SRODKA
PRZYCHOD = CzynnoscFirmy.PRZYCHOD_FINANSOWY
OBOWIAZEK = CzynnoscFirmy.OBOWIAZEK_USTAWOWY


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "czynnosc.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(ROZPOCZECIE, None), cechy=cechy),),
    )
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())
    return k


def _ustaw_koniec(k: Kontekst, dzien: date) -> None:
    with transakcja(k.conn):
        ustaw_zakonczenie(k.conn, dzien)


def _zawies_marzec(k: Kontekst) -> None:
    """Zawieszenie JDG od 1.03.2026 z wznowieniem 1.04.2026, czyli ostatni dzień 31.03.2026."""
    zawies(
        k,
        Zawies(
            od=date(2026, 3, 1),
            zatrudnienie=Zatrudnienie.BRAK,
            dzien_wznowienia=date(2026, 4, 1),
            dzien_wniosku=None,
            wszyscy_wspolnicy=None,
            opieka=False,
            przychody_kasowo=None,
        ),
    )


# Przykłady 001-013 reguły: (nr, cechy, stan, czynność, dzień, dozwolona). Przykład 013 jest osobno, bo to odmowa.
@pytest.mark.parametrize(
    ("cechy", "stan", "czynnosc", "dzien", "dozwolona"),
    [
        pytest.param(JDG, ZAWIESZONA, BIEZACA, date(2026, 3, 15), False, id="001"),
        pytest.param(JDG, ZAWIESZONA, ZOBOWIAZANIE, date(2026, 3, 15), True, id="002"),
        pytest.param(JDG, ZAWIESZONA, OBOWIAZEK, date(2026, 3, 15), True, id="003"),
        pytest.param(JDG, ZAWIESZONA, ZBYCIE, date(2026, 3, 15), True, id="004"),
        pytest.param(JDG, ZAWIESZONA, NALEZNOSC, date(2026, 3, 15), True, id="005"),
        pytest.param(JDG, ZAWIESZONA, PRZYCHOD, date(2026, 3, 15), True, id="006"),
        pytest.param(JDG, ZAWIESZONA, ZABEZPIECZENIE, date(2026, 3, 15), True, id="007"),
        pytest.param(JDG, ZAKONCZONA, BIEZACA, date(2026, 7, 1), False, id="008"),
        pytest.param(JDG, ZAKONCZONA, ZOBOWIAZANIE, date(2026, 7, 1), True, id="009"),
        pytest.param(JDG, DZIALA, BIEZACA, date(2025, 1, 2), True, id="010"),
        pytest.param(SPOLKA_ZOO, ZAWIESZONA, BIEZACA, date(2026, 3, 15), False, id="012"),
    ],
)
def test_regula_przyklady(
    przepisy: ZbiorPrzepisow,
    cechy: Cechy,
    stan: StanDzialalnosci,
    czynnosc: CzynnoscFirmy,
    dzien: date,
    dozwolona: bool,
) -> None:
    o = policz(
        CZYNNOSC_W_ZAWIESZENIU,
        DaneCzynnosci(stan, czynnosc),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=przepisy,
    )
    assert o.ustalenie("dozwolona").wartosc is dozwolona


def test_przyklad_011_przed_rozpoczeciem_ma_ustalenie(przepisy: ZbiorPrzepisow) -> None:
    o = policz(
        CZYNNOSC_W_ZAWIESZENIU,
        DaneCzynnosci(PRZED, ZABEZPIECZENIE),
        cechy=JDG,
        na_dzien=date(2026, 1, 10),
        przepisy=przepisy,
    )
    assert o.ustalenie("dozwolona").wartosc is True
    assert o.ustalenie("przed_rozpoczeciem").wartosc is True


def test_przyklad_013_spolka_zoo_po_koncu_jest_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        policz(
            CZYNNOSC_W_ZAWIESZENIU,
            DaneCzynnosci(ZAKONCZONA, BIEZACA),
            cechy=SPOLKA_ZOO,
            na_dzien=date(2026, 7, 1),
            przepisy=przepisy,
        )
    assert blad.value.kod == "rdzen.spolka_wykreslona"
    assert blad.value.pole == "czynnosc"


def test_cz01_cztery_stany_firmy(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    _zawies_marzec(k)
    _ustaw_koniec(k, date(2026, 6, 30))
    assert stan_na_dzien(k, date(2009, 12, 31)) is PRZED
    assert stan_na_dzien(k, date(2026, 1, 15)) is DZIALA
    assert stan_na_dzien(k, date(2026, 3, 10)) is ZAWIESZONA
    assert stan_na_dzien(k, date(2026, 7, 1)) is ZAKONCZONA


def test_cz02_ostatni_dzien_dziala_nastepny_zakonczona(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    _ustaw_koniec(k, date(2026, 6, 30))
    assert stan_na_dzien(k, date(2026, 6, 30)) is DZIALA
    assert stan_na_dzien(k, date(2026, 7, 1)) is ZAKONCZONA


def test_cz03_dzien_wznowienia_dziala_dzien_przed_zawieszona(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG)
    _zawies_marzec(k)
    assert stan_na_dzien(k, date(2026, 4, 1)) is DZIALA
    assert stan_na_dzien(k, date(2026, 3, 31)) is ZAWIESZONA


def test_usluga_zawieszona_zakaz_i_zwolnienie(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    _zawies_marzec(k)
    dzien = date(2026, 3, 10)
    sprzedaz = sprawdz_czynnosc(k, SprawdzCzynnosc(BIEZACA, dzien))
    zobowiazanie = sprawdz_czynnosc(k, SprawdzCzynnosc(ZOBOWIAZANIE, dzien))
    assert sprzedaz.ustalenie("dozwolona").wartosc is False
    assert zobowiazanie.ustalenie("dozwolona").wartosc is True


def test_usluga_po_koncu_jdg_liczy_z_ostatniego_dnia(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG)
    _ustaw_koniec(k, date(2026, 6, 30))
    o = sprawdz_czynnosc(k, SprawdzCzynnosc(BIEZACA, date(2026, 7, 1)))
    assert o.ustalenie("dozwolona").wartosc is False
