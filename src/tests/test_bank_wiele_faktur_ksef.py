"""Kontrola wyciągu od 1.01.2027 (art. 108g ust. 1 i 3 ustawy o VAT): jeden przelew za kilka faktur
KSeF bez identyfikatora zbiorczego w tytule dostaje ostrzeżenie zamiast przypisania do jednej faktury.

Dowód to wynik kontroli (`Kandydat` z `pewnosc == "niepewne"` i liczbą faktur w powodzie). Przed
1.01.2027 kontroli nie ma, a dostawca nieczynny na dzień płatności nie jest wliczany.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie
from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as cache_kontrahentow
from eliczydlo.kpir import model as kpir_model
from tests.conftest import oznacz_podmiot
from tests.test_ksef_zakup_kurs_okres import _faktura_zakupu

OPIS = "Przelew za FV KSEF-ALFA-1 i KSEF-BETA-2"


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


def _dwie_faktury_ksef(conn):
    _faktura_zakupu(conn, nr="KSEF-ALFA-1", netto="100.00")
    _faktura_zakupu(conn, nr="KSEF-BETA-2", netto="200.00")


def test_przelew_za_dwie_faktury_ksef_po_1_01_2027_dostaje_ostrzezenie(conn):
    _dwie_faktury_ksef(conn)

    kandydat = dopasowanie._wiele_faktur_ksef_w_przelewie(conn, Decimal("300.00"), OPIS, date(2027, 1, 15))

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert "przelew wymienia 2 faktur zakupu z numerem KSeF" in kandydat.powod
    assert "art. 108g" in kandydat.powod


def test_przed_1_01_2027_kontroli_nie_ma(conn):
    _dwie_faktury_ksef(conn)

    assert dopasowanie._wiele_faktur_ksef_w_przelewie(conn, Decimal("300.00"), OPIS, date(2026, 12, 31)) is None


def test_jedna_faktura_w_przelewie_nie_jest_kontrolowana(conn):
    _faktura_zakupu(conn, nr="KSEF-ALFA-1", netto="100.00")

    assert (
        dopasowanie._wiele_faktur_ksef_w_przelewie(
            conn, Decimal("100.00"), "Przelew za FV KSEF-ALFA-1", date(2027, 1, 15)
        )
        is None
    )


def test_dostawca_nieczynny_nie_jest_wliczany(conn):
    _dwie_faktury_ksef(conn)
    (nip_beta,) = conn.execute(
        "SELECT sprzedawca_nip FROM faktura_zakupu WHERE nr_ksef = 'KSEF-BETA-2'"
    ).fetchone()
    cache_kontrahentow.zapisz(
        conn,
        nip=nip_beta,
        adres="ul. Testowa 1",
        nazwa="Dostawca Niezarejestrowany",
        na_dzien=date(2026, 12, 1),
        status_vat="Niezarejestrowany",
    )

    assert dopasowanie._wiele_faktur_ksef_w_przelewie(conn, Decimal("300.00"), OPIS, date(2027, 1, 15)) is None
