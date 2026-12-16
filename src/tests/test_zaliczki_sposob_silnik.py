"""Silnik zaliczek PIT dla sposobów kwartalnego i uproszczonego (art. 44 ustawy o PIT).

Ta sama funkcja `wylicz_narastajaco` co dla miesięcznych. Kwartalna zaliczka wypada tylko za
ostatni miesiąc kwartału, a uproszczona to stała 1/12 podatku od dochodu z zeznania.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob
from tests.conftest import zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(conn: sqlite3.Connection, **nadpisz) -> None:
    pola = dict(
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    pola.update(nadpisz)
    podatki_profil.zapisz(conn, **pola)


def _remanent(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date(2026, int(miesiac[5:7]), 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa programistyczna",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_kwartalne_zaliczka_tylko_za_ostatni_miesiac_kwartalu(conn):
    _profil(conn, zaliczki_sposob="kwartalne")
    _remanent(conn)
    # Kwartalne przysługuje nowemu przedsiębiorcy (pierwszy rok działalności): nie ma badania
    # limitu, więc test nie zależy od kursu euro.
    for miesiac in ("2026-01", "2026-02", "2026-03"):
        _przychod(conn, miesiac, "10000")

    wyniki = {
        m: deklaracja.wylicz_narastajaco(conn, m, m, rok=2026, rok_startu=2026)
        for m in ("2026-01", "2026-02", "2026-03")
    }
    assert wyniki["2026-01"].zaliczka_biezaca == Decimal("0")
    assert wyniki["2026-02"].zaliczka_biezaca == Decimal("0")
    assert wyniki["2026-03"].zaliczka_biezaca > Decimal("0")


def test_uproszczone_stala_jedna_dwunasta_podatku_z_podstawy(conn):
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn)
    zaliczki_sposob.zapisz_podstawe(conn, rok=2026, dochod_r1=Decimal("120000"), dochod_r2=None)
    # Liniowo: 19 % z 120 000 zł = 22 800 zł rocznie, czyli 1 900 zł miesięcznie, niezależnie
    # od tego, ile przychodu jest w danym miesiącu.
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-05", "2026-05", rok=2026, rok_startu=2020)
    assert wynik.zaliczka_biezaca == Decimal("1900")


def test_uproszczone_bez_podstawy_odmawia_zamiast_zgadywac(conn):
    _profil(conn, zaliczki_sposob="uproszczone")
    _remanent(conn)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-05", "2026-05", rok=2026, rok_startu=2020)
    assert blad.value.kod == "podatki.zaliczka_uproszczona_brak_podstawy"


def test_przebieg_mieszany_sposobow_odmawia(conn):
    # Pierwszy profil domykamy dniem przed zmianą, bo baza nie przyjmuje dwóch otwartych okresów.
    _profil(conn, zaliczki_sposob=None, obowiazuje_do=date(2026, 3, 31))
    _profil(conn, obowiazuje_od=date(2026, 4, 1), zaliczki_sposob="uproszczone")
    _remanent(conn)
    with pytest.raises(PodatkiError) as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-03", "2026-04", rok=2026, rok_startu=2020)
    assert blad.value.kod == "podatki.sposob_zaliczek_nieobslugiwany"


def test_miesieczne_bez_wyboru_licza_jak_dotychczas(conn):
    _profil(conn)
    _remanent(conn)
    _przychod(conn, "2026-01", "10000")
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01", rok=2026, rok_startu=2020)
    assert wynik.zaliczka_biezaca > Decimal("0")
