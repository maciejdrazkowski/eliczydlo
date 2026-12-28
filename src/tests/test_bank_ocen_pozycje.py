"""Ocena jednej pozycji wyciągu (`bank.dopasowanie.ocen_pozycje`) daje tę samą pewność i ten sam powód odmowy,
co automat przy `dopasuj_wszystkie`, a nic nie zapisuje.

Wartości liczone ręcznie:
- faktura sprzedaży FV/2026/1 brutto 123,00 zł (100,00 + 23,00 VAT), wpłata +123,00 zł z numerem faktury w tytule:
  pewna para, przypisanie automatyczne (dopasowane 1);
- ta sama para po cofnięciu przypisania: automat jej nie zatwierdza ponownie (dopasowane 0), przeszkoda `cofnieta`;
- faktura zakupu FZ-MPP brutto 20 000,00 zł (VAT 3 739,84 zł), P_18A = 1, próg 15 000 zł, wypłata -20 000,00 zł
  bez podpola /VAT/ w tytule: brak odpowiedzi o MPP, więc para idzie do przejrzenia (dopasowane 0), przeszkoda `mpp`.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.core import db
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _rachunek_wlasny
from tests.test_bank_zaplata_mpp import _platnosc, _zakup


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


def _ocena(conn: sqlite3.Connection, pozycja_id: int) -> dop.Kandydat | None:
    conn.row_factory = sqlite3.Row
    pozycja = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
    return dop.ocen_pozycje(conn, pozycja, roznica_w_kpir=True)


def _stan(conn: sqlite3.Connection, pozycja_id: int) -> tuple[str, str | None]:
    """Pewność zapisana w bazie i przypisana faktura, żeby sprawdzić, że ocena niczego nie zapisała."""
    return conn.execute(
        "SELECT pewnosc_dopasowania, faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()


def _wplata_z_numerem(conn: sqlite3.Connection) -> tuple[int, int]:
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "100.00", "23.00"),))
    pozycja = _dodaj_pozycje(
        conn, data_waluty="2026-09-05", kwota=Decimal("123.00"), opis="ZAPLATA ZA FV/2026/1"
    )
    return faktura, pozycja


def test_para_pewna_dostaje_pewne_bez_przeszkody(conn):
    faktura, pozycja = _wplata_z_numerem(conn)

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id) == ("pewne", faktura)
    assert kandydat.przeszkoda == ""
    assert _stan(conn, pozycja)[1] is None  # ocena niczego nie przypisuje, przypisuje dopiero `dopasuj_wszystkie`
    assert dop.dopasuj_wszystkie(conn, roznica_w_kpir=True).dopasowane_automatycznie == (pozycja,)


def test_para_cofnieta_nie_wraca_jako_pewna(conn):
    _faktura, pozycja = _wplata_z_numerem(conn)
    assert dop.dopasuj_wszystkie(conn, roznica_w_kpir=True).dopasowane_automatycznie == (pozycja,)
    dop.cofnij_przypisanie(conn, pozycja)

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.przeszkoda) == ("niepewne", "cofnieta")
    assert dop.dopasuj_wszystkie(conn, roznica_w_kpir=True).dopasowane_automatycznie == ()


def test_zaplata_zakupu_bez_znacznika_mpp_idzie_do_przejrzenia(conn, tmp_path):
    faktura = _zakup(conn, tmp_path, numer="FZ-MPP", brutto="20000.00", vat="3739.84")
    pozycja = _platnosc(conn, data="2027-01-05", kwota="-20000.00", opis="PRZELEW ZA FZ-MPP")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "mpp")
    assert dop.dopasuj_wszystkie(conn, roznica_w_kpir=True).dopasowane_automatycznie == ()


def test_kwota_zero_nie_ma_oceny(conn):
    pozycja = _dodaj_pozycje(conn, data_waluty="2026-09-05", kwota=Decimal("0.00"), opis="ZERO")

    assert _ocena(conn, pozycja) is None
