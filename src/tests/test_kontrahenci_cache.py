"""Testy `kontrahenci.cache` — cache adresów kontrahentów (tabela
`kontrahenci_cache`, migracja `0010_kontrahenci_cache.sql`), zasilany
przez CLI `kontrahenci sprawdz {nip}`, odczytywany przez `jpk.pkpir`
przy generowaniu K_5B (
Testy tego pliku pokrywają wyłącznie samą
warstwę cache (zapis/odczyt/upsert) — testy decyzji o źródle adresu
K_5B (kontrahent vs. adres firmy, odmowa bez danych) są w
`test_jpk_pkpir.py`."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_pobierz_bez_wpisu_zwraca_none(conn: sqlite3.Connection):
    assert kontrahenci_cache.pobierz(conn, "1112223344") is None


def test_zapisz_i_pobierz(conn: sqlite3.Connection):
    kontrahenci_cache.zapisz(
        conn,
        nip="1112223344",
        nazwa="Dostawca Sp. z o.o.",
        adres="ul. Przemysłowa 14, 05-500 Piaseczno",
        na_dzien=date(2026, 8, 20),
    )
    rekord = kontrahenci_cache.pobierz(conn, "1112223344")
    assert rekord is not None
    assert rekord.nip == "1112223344"
    assert rekord.nazwa == "Dostawca Sp. z o.o."
    assert rekord.adres == "ul. Przemysłowa 14, 05-500 Piaseczno"
    assert rekord.data_zapisu == "2026-08-20"


def test_zapisz_ponownie_dla_tego_samego_nip_nadpisuje(conn: sqlite3.Connection):
    """`kontrahenci_cache` trzyma jeden aktualny stan na NIP, nie
    historię — kolejne `kontrahenci sprawdz {nip}` ma wypierać
    poprzedni zapis."""
    kontrahenci_cache.zapisz(
        conn, nip="1112223344", nazwa="Stara Nazwa", adres="Stary adres",
        na_dzien=date(2026, 1, 1),
    )
    kontrahenci_cache.zapisz(
        conn, nip="1112223344", nazwa="Dostawca Sp. z o.o.",
        adres="ul. Przemysłowa 14, 05-500 Piaseczno", na_dzien=date(2026, 8, 20),
    )
    rekord = kontrahenci_cache.pobierz(conn, "1112223344")
    assert rekord.nazwa == "Dostawca Sp. z o.o."
    assert rekord.adres == "ul. Przemysłowa 14, 05-500 Piaseczno"
    assert rekord.data_zapisu == "2026-08-20"
    # Wciąż jeden wiersz, nie dwa.
    assert conn.execute("SELECT COUNT(*) FROM kontrahenci_cache").fetchone()[0] == 1


def test_zapisz_bez_na_dzien_uzywa_dzisiejszej_daty(conn: sqlite3.Connection):
    kontrahenci_cache.zapisz(conn, nip="9990001122", nazwa="Gmina Testowa", adres="ul. Rynek 1")
    rekord = kontrahenci_cache.pobierz(conn, "9990001122")
    assert rekord.data_zapisu == date.today().isoformat()


def test_zapisz_bez_status_vat_zostaje_none(conn: sqlite3.Connection):
    kontrahenci_cache.zapisz(conn, nip="9990001122", nazwa="Gmina Testowa", adres="ul. Rynek 1")
    rekord = kontrahenci_cache.pobierz(conn, "9990001122")
    assert rekord.status_vat is None


def test_zapisz_ze_status_vat(conn: sqlite3.Connection):
    kontrahenci_cache.zapisz(
        conn,
        nip="1112223344",
        nazwa="Dostawca Sp. z o.o.",
        adres="ul. Przemysłowa 14, 05-500 Piaseczno",
        na_dzien=date(2026, 8, 20),
        status_vat="Czynny",
    )
    rekord = kontrahenci_cache.pobierz(conn, "1112223344")
    assert rekord.status_vat == "Czynny"


def test_wszyscy_pusta_baza_zwraca_pusta_krotke(conn: sqlite3.Connection):
    assert kontrahenci_cache.wszyscy(conn) == ()


def test_wszyscy_zwraca_posortowane_po_nip(conn: sqlite3.Connection):
    kontrahenci_cache.zapisz(
        conn, nip="2000000000", nazwa="Druga Firma", adres="ul. Druga 2", status_vat="Czynny"
    )
    kontrahenci_cache.zapisz(conn, nip="1000000000", nazwa="Pierwsza Firma", adres="ul. Pierwsza 1")
    # Status listy idzie z historii sprawdzeń, a nie z ręcznego zapisu karty: zmieniono źródło danych testu.
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip="1000000000", dzien=date(2026, 8, 1), status_vat="Zwolniony", request_id="R-PIERWSZA"
    )

    wszyscy = kontrahenci_cache.wszyscy(conn)

    assert len(wszyscy) == 2
    assert [w.nip for w in wszyscy] == ["1000000000", "2000000000"]
    assert wszyscy[0].nazwa == "Pierwsza Firma"
    assert wszyscy[0].status_vat == "Zwolniony"
    assert wszyscy[0].data_statusu == "2026-08-01"


def test_wszyscy_data_statusu_z_historii_a_nie_z_recznego_zapisu(conn: sqlite3.Connection):
    """Sprawdzenie sprzed 60 dni („Czynny”), potem ręczny zapis adresu dziś. Lista pokazuje datę
    prawdziwego sprawdzenia, nie datę edycji.

    MUTACJA-DOWOD: przywrócenie `status_vat` i daty z wiersza `kontrahenci_cache` — data_statusu równa dziś.
    """
    dawno = date(2026, 6, 1)
    kontrahenci_cache.zapisz_status_na_dzien(conn, nip="1111111111", dzien=dawno, status_vat="Czynny", request_id="R1")
    kontrahenci_cache.zapisz(
        conn, nip="1111111111", nazwa="Firma", adres="ul. Testowa 1", na_dzien=date(2026, 8, 1), status_vat=None
    )

    (wiersz,) = kontrahenci_cache.wszyscy(conn)

    assert wiersz.status_vat == "Czynny"
    assert wiersz.data_statusu == "2026-06-01"


def test_wszyscy_nowsze_sprawdzenie_wygrywa_nad_starym_zapytaniem_wstecz(conn: sqlite3.Connection):
    """Dziś „Czynny”, potem zapytanie wstecz na dzień sprzed miesiąca dało „Zwolniony”. Lista pokazuje
    status z najnowszego dnia sprawdzenia (dziś), a nie z ostatnio zapisanego zapytania.

    MUTACJA-DOWOD: porządek po `id` zamiast po `dzien` — lista pokazuje „Zwolniony” ze starego dnia.
    """
    dzis = date(2026, 8, 20)
    kontrahenci_cache.zapisz_status_na_dzien(conn, nip="2222222222", dzien=dzis, status_vat="Czynny", request_id="R2")
    kontrahenci_cache.zapisz_status_na_dzien(
        conn, nip="2222222222", dzien=date(2026, 7, 20), status_vat="Zwolniony", request_id="R3"
    )

    (wiersz,) = kontrahenci_cache.wszyscy(conn)

    assert wiersz.status_vat == "Czynny"
    assert wiersz.data_statusu == "2026-08-20"


def test_wszyscy_bez_historii_status_z_karty_bez_daty(conn: sqlite3.Connection):
    """Wpis cache bez sprawdzenia w historii: lista pokazuje ostatni znany status z karty (zachowany przy ręcznej
    edycji), a data sprawdzenia zostaje pusta, bo program jej nie zna. Ręczny zapis nie dostaje daty zapisu.

    MUTACJA-DOWOD: zwracanie `h.status_vat` bez `COALESCE` — status jest `None`, a ekran gubi znany status z karty.
    """
    kontrahenci_cache.zapisz(
        conn, nip="3333333333", nazwa="Ręczny", adres="ul. Ręczna 2", na_dzien=date(2026, 8, 1), status_vat="Czynny"
    )

    (wiersz,) = kontrahenci_cache.wszyscy(conn)

    assert wiersz.status_vat == "Czynny"
    assert wiersz.data_statusu is None
