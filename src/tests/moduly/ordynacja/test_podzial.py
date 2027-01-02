"""Podział wpłat na należność i odsetki: przykłady PW1 do PW4 i reguły rachunku.

Oczekiwane kwoty są przepisane z przykładów, a nie wyliczone kodem. Odsetki liczą się na przepisach testowych ze stopą
10,5 % od 5.03.2026, jak w przykładach.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja.dane_podzial import DlugWplat
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga_podzial import podziel_wplaty
from eliczydlo.silnik.kontekst import Kontekst
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.ordynacja.przepisy_odsetki import PrzepisyOdsetek


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "podzial.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    # Firma testowa to JDG z KPiR od 1.01.2026, a przykłady są w 2026 roku.
    return replace(kontekst_testowy(conn), przepisy=PrzepisyOdsetek())


def _wplata(dzien: date, kwota: str) -> WplataNaDlug:
    return WplataNaDlug(dzien=dzien, kwota=Decimal(kwota))


# PW1: dług 5 000 z terminem 20.04.2026, wpłata 5 000 dnia 20.05.2026. Odsetki 5 000 × 30 × 10,5 % ÷ 365 = 43,15,
# czyli 43. Na należność idzie 5 000 × 5 000 ÷ 5 043 = 4 957,37, więc wpłata pokrywa 42,63 odsetek, a zostaje 42,63.
def test_przyklad_pw1_wplata_dzieli_sie_na_naleznosc_i_odsetki(k: Kontekst) -> None:
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 4, 20))
    stan = podziel_wplaty(k, (dlug,), (_wplata(date(2026, 5, 20), "5000"),), date(2026, 5, 20))[0]
    assert stan.pozostalo == Decimal("42.63")
    assert stan.zaplacono_odsetek == Decimal("42.63")
    assert stan.odsetki == Decimal("0.37")
    assert stan.zalatwiono is None


# PW2: jak PW1, ale wpłata 26.04.2026. Sześć dni daje 8,63, a próg to 8,70, więc cała wpłata idzie na należność.
def test_przyklad_pw2_prog_odsetek_wplata_zamyka_dlug(k: Kontekst) -> None:
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 4, 20))
    stan = podziel_wplaty(k, (dlug,), (_wplata(date(2026, 4, 26), "5000"),), date(2026, 4, 26))[0]
    assert stan.pozostalo == Decimal("0")
    assert stan.zaplacono_odsetek == Decimal("0")
    assert stan.zalatwiono == date(2026, 4, 26)


# PW3: długi 5 000 (termin 20.04.2026) i 1 000 (termin 20.05.2026), wpłata 6 000 dnia 20.05.2026. Pierwszy dług bierze
# 5 000 i odsetki 43, czyli 5 043. Drugi dostaje resztę 957 w terminie, więc zostaje 43.
def test_przyklad_pw3_nadwyzka_idzie_na_nastepny_dlug(k: Kontekst) -> None:
    dlugi = (
        DlugWplat(kwota=Decimal("5000"), termin=date(2026, 4, 20)),
        DlugWplat(kwota=Decimal("1000"), termin=date(2026, 5, 20)),
    )
    pierwszy, drugi = podziel_wplaty(k, dlugi, (_wplata(date(2026, 5, 20), "6000"),), date(2026, 5, 20))
    assert pierwszy.pozostalo == Decimal("0")
    assert pierwszy.zaplacono_odsetek == Decimal("43")
    assert pierwszy.zalatwiono == date(2026, 5, 20)
    assert drugi.pozostalo == Decimal("43")
    assert drugi.zalatwiono is None


# PW4: jak PW1, ale dług bez odsetek. Cała wpłata 5 000 idzie na należność, więc 5 000 minus 5 000 daje 0 i brak odsetek.
def test_przyklad_pw4_dlug_bez_odsetek_wplata_idzie_na_naleznosc(k: Kontekst) -> None:
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 4, 20), bez_odsetek_od_dlugu=True)
    stan = podziel_wplaty(k, (dlug,), (_wplata(date(2026, 5, 20), "5000"),), date(2026, 5, 20))[0]
    assert stan.pozostalo == Decimal("0")
    assert stan.odsetki == Decimal("0")
    assert stan.zalatwiono == date(2026, 5, 20)


def test_zwrot_zmniejsza_najpozniejsze_wplaty_do_swojego_dnia(k: Kontekst) -> None:
    # Zwrot 2 000 dnia 15.05 zmniejsza wpłatę 5 000 z 10.05, więc zostaje 3 000 i na należność zostaje 2 000.
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 5, 20))
    wplaty = (_wplata(date(2026, 5, 10), "5000"), _wplata(date(2026, 5, 15), "-2000"))
    stan = podziel_wplaty(k, (dlug,), wplaty, date(2026, 5, 20))[0]
    assert stan.pozostalo == Decimal("2000")
    assert stan.zalatwiono is None


def test_zwrot_sprzed_wplaty_jej_nie_zmniejsza(k: Kontekst) -> None:
    # Zwrot z 1.05 nie ma wcześniejszej wpłaty, więc wpłata 5 000 z 10.05 zostaje cała i domyka dług.
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 5, 20))
    wplaty = (_wplata(date(2026, 5, 1), "-2000"), _wplata(date(2026, 5, 10), "5000"))
    stan = podziel_wplaty(k, (dlug,), wplaty, date(2026, 5, 20))[0]
    assert stan.pozostalo == Decimal("0")
    assert stan.zalatwiono == date(2026, 5, 10)


def test_czesc_zwrotu_ponad_wplaty_nic_nie_zmienia(k: Kontekst) -> None:
    # Zwrot 3 000 przy wpłacie 1 000 zeruje wpłatę, a nadwyżka 2 000 nie zmienia już nic, więc dług zostaje 5 000.
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 5, 20))
    wplaty = (_wplata(date(2026, 5, 10), "1000"), _wplata(date(2026, 5, 15), "-3000"))
    stan = podziel_wplaty(k, (dlug,), wplaty, date(2026, 5, 20))[0]
    assert stan.pozostalo == Decimal("5000")
    assert stan.zalatwiono is None


def test_kwota_zero_przepuszcza_wszystkie_wplaty(k: Kontekst) -> None:
    dlugi = (
        DlugWplat(kwota=Decimal("0"), termin=date(2026, 4, 20)),
        DlugWplat(kwota=Decimal("1000"), termin=date(2026, 5, 20)),
    )
    zerowy, drugi = podziel_wplaty(k, dlugi, (_wplata(date(2026, 5, 10), "1000"),), date(2026, 5, 20))
    assert zerowy.pozostalo == Decimal("0")
    assert zerowy.zalatwiono is None
    assert drugi.pozostalo == Decimal("0")
    assert drugi.zalatwiono == date(2026, 5, 10)


def test_koniec_odsetek_wplata_pozniejsza_liczy_sie_z_tym_dniem(k: Kontekst) -> None:
    # Odsetki stoją od 26.04.2026, więc wpłata 30.05.2026 liczy się jak z 26.04: sześć dni to 8,63, a to poniżej progu.
    # Dzień, w którym dług się zamknął, to jednak prawdziwy dzień wpłaty.
    dlug = DlugWplat(kwota=Decimal("5000"), termin=date(2026, 4, 20), koniec_odsetek=date(2026, 4, 26))
    stan = podziel_wplaty(k, (dlug,), (_wplata(date(2026, 5, 30), "5000"),), date(2026, 5, 30))[0]
    assert stan.pozostalo == Decimal("0")
    assert stan.odsetki == Decimal("0")
    assert stan.zalatwiono == date(2026, 5, 30)

