"""Profil podatkowy od dnia rozpoczęcia działalności.

Działalność zaczęła się 13.07.2026, a profil obejmuje ją od tego samego dnia.
W miesiącu startu składki i zaliczki rozstrzyga się od dnia rozpoczęcia, więc
dni przed nim nie wymagają profilu. Luka w profilu po rozpoczęciu działalności
dalej odmawia `podatki.brak_profilu`.

Oczekiwana składka zdrowotna przy zerowym dochodzie to minimum 2026:
9 % × 4 806 zł = 432,54 zł. Pierwszy miesiąc działalności nie ma poprzednika
w księdze, więc liczy się z minimum (art. 81 ust. 2c ustawy o świadczeniach
opieki zdrowotnej)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.podatki import deklaracja, profil as podatki_profil
from tests.conftest import zasiej_zbieg_tytulow

START = date(2026, 7, 13)
MINIMUM_2026 = Decimal("432.54")


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(conn: sqlite3.Connection, **nadpisz):
    pola = dict(
        obowiazuje_od=START,
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    return podatki_profil.zapisz(conn, **pola)


def test_start_w_srodku_miesiaca_liczy_sie_bez_odmowy(conn: sqlite3.Connection):
    _profil(conn)

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07", od_dzialalnosci=START)

    assert wynik.skladka_zdrowotna == MINIMUM_2026
    assert (wynik.zaliczka_narastajaco, wynik.zaliczka_biezaca) == (Decimal("0"), Decimal("0"))


def test_bez_daty_startu_startem_jest_najstarszy_profil(conn: sqlite3.Connection):
    _profil(conn)

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07")

    assert wynik.skladka_zdrowotna == MINIMUM_2026


def test_forma_miesiaca_startu_jest_z_dnia_rozpoczecia(conn: sqlite3.Connection):
    _profil(conn)

    assert deklaracja.forma_w_okresie(conn, "2026-07", START) == "liniowy"
    with pytest.raises(PodatkiError) as blad:
        deklaracja.forma_w_okresie(conn, "2026-07", date(2026, 7, 1))
    assert blad.value.kod == "podatki.brak_profilu"


def test_skladka_za_lipiec_wg_profilu_od_dnia_rozpoczecia(conn: sqlite3.Connection):
    _profil(conn)

    wynik = deklaracja.skladka_za_miesiac_wg_profilu(conn, "2026-07", od_dzialalnosci=START)

    assert (wynik.forma, wynik.skladka) == ("liniowy", MINIMUM_2026)


def test_wydruk_zaliczki_za_start_bez_odmowy(conn: sqlite3.Connection):
    _profil(conn)

    tresc = deklaracja.generuj_wydruk(
        conn,
        koniec_dzialalnosci=None,
        miesiac_startowy="2026-07",
        miesiac_docelowy="2026-07",
        dzisiaj=date(2026, 7, 28),
        nip_firmy="1122003017",
        od_dzialalnosci=START,
    )

    assert "2026-07" in tresc


def test_luka_w_profilu_po_starcie_odmawia(conn: sqlite3.Connection):
    _profil(conn, obowiazuje_do=date(2026, 8, 31))
    _profil(conn, obowiazuje_od=date(2026, 9, 6), status_vat="czynny")

    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-09", od_dzialalnosci=START)
    assert blad.value.kod == "podatki.brak_profilu"
    assert "2026-09-01" in str(blad.value)

    # Miesiąc w całości objęty profilem nadal się liczy.
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08", od_dzialalnosci=START)
    assert wynik.skladka_zdrowotna == MINIMUM_2026


def test_profil_zaczynajacy_sie_w_srodku_miesiaca_po_starcie_odmawia(conn: sqlite3.Connection):
    _profil(conn, obowiazuje_od=date(2026, 7, 20))

    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-07", od_dzialalnosci=START)
    assert blad.value.kod == "podatki.brak_profilu"
    assert "2026-07-13" in str(blad.value)


def test_zmiana_formy_w_srodku_miesiaca_bierze_forme_z_dnia_rozpoczecia(conn: sqlite3.Connection):
    """Miesiąc nie dzieli się na dwie formy: bierze formę z dnia, od którego
    działalność jest objęta profilem, jak wcześniej bierze ją z pierwszego dnia."""
    _profil(conn, obowiazuje_do=date(2026, 7, 20), forma_opodatkowania="skala")
    _profil(conn, obowiazuje_od=date(2026, 7, 21), status_vat="czynny")

    assert deklaracja.forma_w_okresie(conn, "2026-07", START) == "skala"


START_Z_DATA_PROFILU = date(2026, 3, 15)


def test_profil_od_startu_dopisany_przed_pozniejszym_profilem_dostaje_koniec(conn: sqlite3.Connection):
    """Start 15.03.2026. Pierwszy profil wpisano od 23.12.2026, a potem dopisano profil od startu tej samej formy.
    Dawniej zapis odmawiał nakładania okresów. Teraz profil od startu kończy się 22.12.2026 (dzień przed
    późniejszym profilem), a miesiące od kwietnia liczą się bez luki.

    Liczby ręcznie: minimum składki zdrowotnej 2026 = 9 % × 4 806 zł = 432,54 zł. Składka za kwiecień
    przy zerowym dochodzie to to minimum, bo kwiecień ma profil od startu."""
    _profil(conn, obowiazuje_od=date(2026, 12, 23))
    _profil(conn, obowiazuje_od=START_Z_DATA_PROFILU, od_dzialalnosci=START_Z_DATA_PROFILU)

    profile = sorted(podatki_profil.lista(conn), key=lambda p: p.obowiazuje_od)
    assert [(p.obowiazuje_od, p.obowiazuje_do) for p in profile] == [
        (START_Z_DATA_PROFILU, date(2026, 12, 22)),
        (date(2026, 12, 23), None),
    ]

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-04", "2026-04", od_dzialalnosci=START_Z_DATA_PROFILU)
    assert wynik.skladka_zdrowotna == MINIMUM_2026


def test_profil_od_startu_z_wczesniejszym_profilem_nie_zmienia_formy_w_srodku_roku(conn: sqlite3.Connection):
    """Profil liniowy 15.03–31.03.2026, profil skali od 1.09.2026 bez końca. Dopisany profil skali od 1.04.2026 nie jest
    najwcześniejszy, więc nie dostaje końca 31.08.2026: zmiana formy w kwietniu byłaby poza 1 stycznia. Zapis odmawia
    nakładania i kartoteka zostaje dwa profile.
    Liczby: start 15.03.2026, dwa profile przed zapisem, po odmowie dalej dwa."""
    _profil(conn, obowiazuje_od=START_Z_DATA_PROFILU, obowiazuje_do=date(2026, 3, 31), forma_opodatkowania="liniowy")
    _profil(conn, obowiazuje_od=date(2026, 9, 1), forma_opodatkowania="skala")

    with pytest.raises((PodatkiError, sqlite3.IntegrityError)):
        _profil(
            conn,
            obowiazuje_od=date(2026, 4, 1),
            forma_opodatkowania="skala",
            od_dzialalnosci=START_Z_DATA_PROFILU,
        )
    conn.rollback()

    profile = sorted(podatki_profil.lista(conn), key=lambda p: p.obowiazuje_od)
    assert [(p.obowiazuje_od, p.obowiazuje_do, p.forma_opodatkowania) for p in profile] == [
        (START_Z_DATA_PROFILU, date(2026, 3, 31), "liniowy"),
        (date(2026, 9, 1), None, "skala"),
    ]
