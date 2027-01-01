"""Kontrola wyciągu od 1.01.2027 (art. 108g ust. 1 i 3 ustawy o VAT): jeden przelew za kilka faktur
KSeF bez identyfikatora zbiorczego w tytule dostaje ostrzeżenie zamiast przypisania do jednej faktury.

Dowód to wynik kontroli (`Kandydat` z `pewnosc == "niepewne"` i liczbą faktur w powodzie). Przed
1.01.2027 kontroli nie ma. Obowiązek zależy od obu stron na dzień płatności: firma nieczynna
wyłącza kontrolę, a dostawca nieczynny według wykazu na ten dzień też ją wyłącza.

Wartości oczekiwane liczone ręcznie: dwie faktury po 12 300,00 zł brutto (netto 10 000,00 zł,
VAT 23 % = 2 300,00 zł), razem 24 600,00 zł w jednym przelewie 4.01.2027 r.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as cache_kontrahentow
from eliczydlo.kpir import model as kpir_model
from tests.stare_fikstury import oznacz_podmiot, oznacz_profil_vat

OPIS = "Przelew za FV KSEF-ALFA-1 i KSEF-BETA-2"
DZIEN_PLATNOSCI = date(2027, 1, 4)
KWOTA_PRZELEWU = Decimal("24600.00")
NIP_ALFA = "1112223344"
NIP_BETA = "2223334455"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


def _status_nabywcy(conn: sqlite3.Connection, status: str) -> None:
    oznacz_profil_vat(conn, status_vat=status)


def _faktura(conn: sqlite3.Connection, *, nr: str, nip: str, netto: str, vat: str) -> None:
    brutto = str(Decimal(netto) + Decimal(vat))
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', '2026-12-20', '2026-12-20',
                  '2026-12-20', '2026-12-20', ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (nr, f"FZ/{nr}", nip, netto, vat, brutto),
    )
    conn.commit()


def _dwie_faktury_ksef(conn: sqlite3.Connection) -> None:
    _faktura(conn, nr="KSEF-ALFA-1", nip=NIP_ALFA, netto="10000.00", vat="2300.00")
    _faktura(conn, nr="KSEF-BETA-2", nip=NIP_BETA, netto="10000.00", vat="2300.00")


def _wykaz_na_dzien(conn: sqlite3.Connection, nip: str, status: str, dzien=DZIEN_PLATNOSCI) -> None:
    cache_kontrahentow.zapisz_status_na_dzien(
        conn, nip=nip, dzien=dzien, status_vat=status, request_id="REQ-TEST"
    )


def test_przelew_za_dwie_faktury_ksef_po_1_01_2027_dostaje_ostrzezenie(conn):
    _status_nabywcy(conn, "czynny")
    _dwie_faktury_ksef(conn)
    _wykaz_na_dzien(conn, NIP_ALFA, "Czynny")
    _wykaz_na_dzien(conn, NIP_BETA, "Czynny")

    kandydat = dopasowanie._wiele_faktur_ksef_w_przelewie(conn, KWOTA_PRZELEWU, OPIS, DZIEN_PLATNOSCI)

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "przelew wymienia 2 faktur zakupu z numerem KSeF" in kandydat.powod
    assert "art. 108g" in kandydat.powod


def test_nabywca_zwolniony_nie_dostaje_ostrzezenia_o_wielu_fakturach(conn):
    # Firma zwolniona z VAT nie jest podatnikiem czynnym, więc art. 108g jej nie dotyczy,
    # nawet gdy oba wykazy pokazują dostawców czynnych.
    _status_nabywcy(conn, "zwolniony")
    _dwie_faktury_ksef(conn)
    _wykaz_na_dzien(conn, NIP_ALFA, "Czynny")
    _wykaz_na_dzien(conn, NIP_BETA, "Czynny")

    assert dopasowanie._wiele_faktur_ksef_w_przelewie(conn, KWOTA_PRZELEWU, OPIS, DZIEN_PLATNOSCI) is None


def test_przed_1_01_2027_kontroli_nie_ma(conn):
    _status_nabywcy(conn, "czynny")
    _dwie_faktury_ksef(conn)
    _wykaz_na_dzien(conn, NIP_ALFA, "Czynny", dzien=date(2026, 12, 31))
    _wykaz_na_dzien(conn, NIP_BETA, "Czynny", dzien=date(2026, 12, 31))

    assert (
        dopasowanie._wiele_faktur_ksef_w_przelewie(conn, KWOTA_PRZELEWU, OPIS, date(2026, 12, 31))
        is None
    )


def test_jedna_faktura_w_przelewie_nie_jest_kontrolowana(conn):
    _status_nabywcy(conn, "czynny")
    _faktura(conn, nr="KSEF-ALFA-1", nip=NIP_ALFA, netto="81.30", vat="18.70")

    assert (
        dopasowanie._wiele_faktur_ksef_w_przelewie(
            conn, Decimal("100.00"), "Przelew za FV KSEF-ALFA-1", DZIEN_PLATNOSCI
        )
        is None
    )


def test_dostawca_nieczynny_wedlug_wykazu_na_dzien_nie_jest_wliczany(conn):
    # Cache trzyma „Czynny” dla BETA, ale wykaz na 4.01.2027 mówi „Zwolniony”: liczy się dzień płatności.
    _status_nabywcy(conn, "czynny")
    _dwie_faktury_ksef(conn)
    _wykaz_na_dzien(conn, NIP_ALFA, "Czynny")
    _wykaz_na_dzien(conn, NIP_BETA, "Zwolniony")

    assert dopasowanie._wiele_faktur_ksef_w_przelewie(conn, KWOTA_PRZELEWU, OPIS, DZIEN_PLATNOSCI) is None
