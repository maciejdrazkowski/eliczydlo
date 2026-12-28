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
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje, _kasowa_z_zaplata_reczna, _rachunek_wlasny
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
    faktura = _zakup(conn, tmp_path, numer="FZ-MPP", brutto="20000.00", vat="3739.84", data="2026-12-01")
    pozycja = _platnosc(conn, data="2026-12-05", kwota="-20000.00", opis="PRZELEW ZA FZ-MPP")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "mpp")
    assert dop.dopasuj_wszystkie(conn, roznica_w_kpir=True).dopasowane_automatycznie == ()


def test_kwota_zero_nie_ma_oceny(conn):
    pozycja = _dodaj_pozycje(conn, data_waluty="2026-09-05", kwota=Decimal("0.00"), opis="ZERO")

    assert _ocena(conn, pozycja) is None


def test_mpp_bez_pewnej_pary_nie_dostaje_przeszkody(conn, tmp_path):
    """Dwie faktury po 20 000,00 zł z P_18A = 1 i przelew bez numeru: kandydat jest niepewny już przed odpowiedzią
    o MPP, więc przeszkoda MPP mu nie przypada. Komunikat o MPP zostaje w powodzie, bez zmiany pewności."""
    _zakup(conn, tmp_path, numer="FZ-A", brutto="20000.00", vat="3739.84", data="2026-12-01")
    _zakup(conn, tmp_path, numer="FZ-B", brutto="20000.00", vat="3739.84", data="2026-12-01")
    pozycja = _platnosc(conn, data="2026-12-05", kwota="-20000.00", opis="PRZELEW BEZ NUMERU")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert kandydat.pewnosc == "niepewne"
    assert kandydat.przeszkoda == ""
    assert "w MPP" in kandydat.powod


def test_para_cofnieta_z_obowiazkiem_mpp_daje_cofnieta(conn, tmp_path):
    """Pewna para z obowiązkiem MPP (P_18A = 1, brak /VAT/ w opisie), którą właściciel cofnął: przeszkoda to
    cofnięcie, bo ma pierwszeństwo przed pytaniem o MPP."""
    faktura = _zakup(conn, tmp_path, numer="FZ-COF", brutto="24600.00", vat="4600.00", data="2026-12-01")
    pozycja = _platnosc(conn, data="2026-12-05", kwota="-24600.00", opis="PRZELEW ZA FZ-COF")
    conn.execute(
        "INSERT INTO wyciag_pozycja_cofnieta_para (pozycja_id, typ, faktura_id) VALUES (?, 'zakup', ?)",
        (pozycja, faktura),
    )
    conn.commit()

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "cofnieta")


def test_zaplata_walutowa_z_roznica_daje_przeszkode_waluta(conn):
    """Faktura w EUR z numerem w tytule, na rachunku w EUR: para pewna, ale różnica kursowa (art. 24c) wymaga kursu."""
    _rachunek_wlasny(conn, "PL1", "EUR")
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "100.00", "23.00"),), waluta="EUR")
    pozycja = _dodaj_pozycje(conn, rachunek_wlasny="PL1", kwota=Decimal("123.00"), opis="ZAPLATA ZA FV/2026/1")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "waluta")


def test_wplata_ponad_reszte_faktury_daje_przeszkode_reszta(conn):
    """Faktura kasowa 1230,00 zł z ręczną zapłatą 1000,00 zł: reszta to 230,00 zł, a przelew 1230,00 zł z numerem
    w tytule ją przekracza."""
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    _kasowa_z_zaplata_reczna(conn, faktura, "1000.00")
    pozycja = _dodaj_pozycje(conn, data_waluty="2026-09-10", kwota=Decimal("1230.00"), opis="FV/2026/1")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "reszta")


def test_przekroczenie_kasowe_daje_przeszkode_nadplata(conn, monkeypatch):
    """Gałąź nadpłaty stoi za odmową reszty, więc w zwykłych danych nie jest osiągalna przy pełnej reszcie.
    Werdykt `przekroczenie_brutto` podstawiamy, żeby sprawdzić przeszkodę i zachowanie komunikatu w powodzie."""
    from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy

    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="FV/2026/1")
    monkeypatch.setattr(podatki_vat_kasowy, "przekroczenie_brutto", lambda *_a: "komunikat przekroczenia")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "nadplata")
    assert "komunikat przekroczenia" in kandydat.powod


def test_reczna_ta_sama_wplata_daje_przeszkode_reczna_wplata(conn, monkeypatch):
    """Ta sama wpłata ręcznie i z wyciągu. Werdykt `reczna_ta_sama_wplata` podstawiamy: przy kasowej fakturze
    zapłata ręczna zmniejsza resztę, więc odmowa reszty wyprzedza tę bramkę."""
    from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy

    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
    pozycja = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="FV/2026/1")
    monkeypatch.setattr(podatki_vat_kasowy, "reczna_ta_sama_wplata", lambda *_a: "komunikat ręcznej wpłaty")

    kandydat = _ocena(conn, pozycja)

    assert kandydat is not None
    assert (kandydat.pewnosc, kandydat.faktura_id, kandydat.przeszkoda) == ("niepewne", faktura, "reczna_wplata")
    assert "komunikat ręcznej wpłaty" in kandydat.powod
