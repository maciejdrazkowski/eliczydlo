"""Testy `rejestr_vat.korekty`: proporcja z art. 90, pojazd z art. 86a, korekta
środka trwałego z art. 91 ust. 7a, termin VAT-26 i ulga na złe długi.

Oczekiwane wartości liczone ręcznie z przepisu, w komentarzach rachunek."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import korekty
from eliczydlo.rejestr_vat import model as rv
from tests.test_rejestr_vat_model import plik_xml_zakupu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura_zakupu(conn: sqlite3.Connection, *, netto: str, vat: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca Sp. z o.o.', '1122003017',
                  '2026-09-10', '2026-09-10', '2026-09-10', '2026-09-10', ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        ("9999999999-20260905-ABCDEF123456-A1", netto, vat,
         str(Decimal(netto) + Decimal(vat))),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _wiersz_zakupu(conn: sqlite3.Connection, rv_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)).fetchone()


# --- proporcja z art. 90 ---

def test_proporcja_80_procent_z_obrotu_daje_odliczenie_800_zl_z_vat_1000(conn):
    # 800 / 1000 = 80 %, VAT 1000 zł * 0,80 = 800,00 zł.
    proporcja = korekty.proporcja_art90(Decimal("800"), Decimal("1000"))
    assert proporcja == Decimal("0.8")
    faktura_id = _faktura_zakupu(conn, netto="5000.00", vat="1000.00")
    wiersz = _wiersz_zakupu(
        conn, rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="czesciowe", proporcja=proporcja)
    )
    assert wiersz["k_43"] == "800.00"


def test_proporcja_zaokragla_w_gore_do_pelnego_procenta():
    # 1/3 = 33,33 %, ust. 4 zaokrągla w górę do 34 %.
    assert korekty.proporcja_art90(Decimal("1"), Decimal("3")) == Decimal("0.34")
    # 80 % dokładnie zostaje 80 %, a nie 81 %.
    assert korekty.proporcja_art90(Decimal("800"), Decimal("1000")) == Decimal("0.80")


def test_proporcja_bez_obrotu_albo_z_obrotem_wiekszym_od_ogolu_to_odmowa():
    with pytest.raises(ValueError, match="art. 90"):
        korekty.proporcja_art90(Decimal("0"), Decimal("0"))
    with pytest.raises(ValueError, match="art. 90"):
        korekty.proporcja_art90(Decimal("1001"), Decimal("1000"))


# --- pojazd z art. 86a ---

def test_paliwo_230_zl_vat_bez_ewidencji_przebiegu_daje_115_zl(conn):
    # Pojazd mieszany bez ewidencji: 50 % z 230,00 zł = 115,00 zł.
    faktura_id = _faktura_zakupu(conn, netto="1000.00", vat="230.00")
    wiersz = _wiersz_zakupu(
        conn,
        korekty.zasilanie_zakup_pojazdu(
            conn,
            faktura_id,
            przewoz_10_osob=False,
            na_dzien=date(2026, 1, 1),
            wylacznie_dzialalnosc=True,
            ewidencja_przebiegu=False,
        ),
    )
    assert wiersz["prawo_do_odliczenia"] == "czesciowe"
    assert wiersz["proporcja_odliczenia"] == "0.5"
    assert wiersz["k_43"] == "115.00"


def test_pojazd_wylacznie_firmowy_z_ewidencja_odlicza_cala_kwote(conn):
    faktura_id = _faktura_zakupu(conn, netto="1000.00", vat="230.00")
    wiersz = _wiersz_zakupu(
        conn,
        korekty.zasilanie_zakup_pojazdu(
            conn,
            faktura_id,
            przewoz_10_osob=False,
            na_dzien=date(2026, 1, 1),
            wylacznie_dzialalnosc=True,
            ewidencja_przebiegu=True,
        ),
    )
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "230.00"


def test_pojazd_wylacznie_firmowy_bez_ewidencji_to_polowa_nie_cala(conn):
    # Wyłączność nie wystarcza bez ewidencji: program jej nie zgaduje.
    assert korekty.udzial_pojazdu_art86a(
        przewoz_10_osob=False, wylacznie_dzialalnosc=True, ewidencja_przebiegu=False,
        na_dzien=date(2026, 1, 1),
    ) == Decimal("0.5")


def test_pojazd_przewoz_10_osob_odlicza_cala_kwote_bez_ewidencji(conn):
    faktura_id = _faktura_zakupu(conn, netto="1000.00", vat="230.00")
    wiersz = _wiersz_zakupu(
        conn,
        korekty.zasilanie_zakup_pojazdu(
            conn,
            faktura_id,
            przewoz_10_osob=True,
            na_dzien=date(2026, 1, 1),
            wylacznie_dzialalnosc=False,
            ewidencja_przebiegu=False,
        ),
    )
    assert wiersz["prawo_do_odliczenia"] == "pelne"
    assert wiersz["k_43"] == "230.00"


# --- VAT-26 ---

def test_vat26_pierwszy_wydatek_4_01_2027_z_jpk_15_02_2027_do_15_02_2027():
    # Termin 25.02.2027, ale JPK za 01.2027 poszedł 15.02.2027: wcześniejsza data wygrywa.
    assert korekty.termin_vat26(
        date(2027, 1, 4), data_wyslania_jpk=date(2027, 2, 15)
    ) == date(2027, 2, 15)


def test_vat26_bez_wysylki_jpk_to_25_dzien_nastepnego_miesiaca():
    assert korekty.termin_vat26(date(2027, 1, 4)) == date(2027, 2, 25)


def test_vat26_wydatek_w_grudniu_przechodzi_na_styczen():
    assert korekty.termin_vat26(date(2026, 12, 5)) == date(2027, 1, 25)


def test_vat26_jpk_wyslany_po_25_dniu_nie_przesuwa_terminu():
    assert korekty.termin_vat26(
        date(2027, 1, 4), data_wyslania_jpk=date(2027, 2, 26)
    ) == date(2027, 2, 25)


# --- korekta środka trwałego z art. 91 ust. 7a ---

def test_srodek_oddany_w_2024_zmiana_w_2026_daje_trzy_raty_po_2000_zl():
    # Okres korekty: 2024-2028 (5 lat, rok oddania to pierwszy). Rata roczna 10 000 / 5 = 2000 zł.
    # Zmiana w 2026 zostawia lata 2026, 2027, 2028: 3 x 2000 = 6000 zł. Każda rata w deklaracji
    # za pierwszy okres roku następnego (art. 91 ust. 3), więc klucze to 2027-01, 2028-01, 2029-01.
    kwoty = korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("20000"),
        vat=Decimal("10000"),
        rok_oddania=2024,
        lata=5,
        rok_zmiany=2026,
    )
    assert kwoty == {
        "2027-01": Decimal("2000.00"),
        "2028-01": Decimal("2000.00"),
        "2029-01": Decimal("2000.00"),
    }


def test_nieruchomosc_oddana_w_2024_zmiana_w_2026_daje_osiem_rat_po_1000_zl():
    # Okres 10 lat: 2024-2033, rata 10 000 / 10 = 1000 zł. Zmiana w 2026 zostawia lata 2026-2033,
    # czyli 8 rat: 8 x 1000 = 8000 zł, klucze 2027-01 do 2034-01.
    kwoty = korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("20000"),
        vat=Decimal("10000"),
        rok_oddania=2024,
        lata=10,
        rok_zmiany=2026,
    )
    assert list(kwoty) == [f"{rok}-01" for rok in range(2027, 2035)]
    assert set(kwoty.values()) == {Decimal("1000.00")}
    assert sum(kwoty.values()) == Decimal("8000.00")


def test_zmiana_po_koncu_okresu_korekty_nie_daje_nic():
    # Środek 2016 (okres 2016-2020), zmiana w 2026: poza okresem, zero rat. Nieruchomość 2016 to
    # okres 2016-2025, więc zmiana w 2026 też jest poza nim.
    assert korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("20000"), vat=Decimal("4600"), rok_oddania=2016, lata=5,
        rok_zmiany=2026,
    ) == {}
    assert korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("20000"), vat=Decimal("4600"), rok_oddania=2016, lata=10,
        rok_zmiany=2026,
    ) == {}


def test_zmiana_przed_oddaniem_odmowa_z_przepisem_ust_7d():
    # Zmiana w 2023, a środek oddany w 2024: okres korekty z ust. 2 zaczyna się w 2024, więc to nie
    # jest korekta z ust. 7a. Program jej nie liczy i odmawia, zamiast rozkładać harmonogram na lata.
    with pytest.raises(ValueError, match="art. 91 ust. 7d"):
        korekty.korekty_art91_ust7a(
            wartosc_poczatkowa=Decimal("20000"), vat=Decimal("4600"), rok_oddania=2024, lata=5,
            rok_zmiany=2023,
        )


def test_srodek_20000_zl_netto_przed_czynnym_vat_daje_920_zl_co_rok_od_01_2028():
    # Oddany i zmieniony w 2027: pięć lat 2027-2031, każdy rok 4600 / 5 = 920 zł, klucze od 2028-01.
    kwoty = korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("20000"), vat=Decimal("4600"), rok_oddania=2027, lata=5,
        rok_zmiany=2027,
    )
    assert kwoty == {
        "2028-01": Decimal("920.00"),
        "2029-01": Decimal("920.00"),
        "2030-01": Decimal("920.00"),
        "2031-01": Decimal("920.00"),
        "2032-01": Decimal("920.00"),
    }


def test_srodek_o_wartosci_rownej_progowi_nie_jest_korygowany():
    # Art. 91 ust. 7a: korekta dla wartości powyżej 15 000 zł, próg wyłączny.
    assert korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("15000"), vat=Decimal("3450"), rok_oddania=2027, lata=5,
        rok_zmiany=2027,
    ) == {}


def test_korekta_roczna_sumuje_sie_do_vat_z_reszta_w_ostatnim_roku():
    # 1000,01 / 5 = 200,002 -> 200,00 zł cztery razy, ostatni rok 200,01 zł.
    kwoty = korekty.korekty_art91_ust7a(
        wartosc_poczatkowa=Decimal("20000"), vat=Decimal("1000.01"), rok_oddania=2027, lata=5,
        rok_zmiany=2027,
    )
    assert list(kwoty.values())[:4] == [Decimal("200.00")] * 4
    assert list(kwoty.values())[4] == Decimal("200.01")
    assert sum(kwoty.values()) == Decimal("1000.01")


# --- ulga na złe długi z art. 89a ---

def test_zle_dlugi_termin_platnosci_10_01_2027_daje_okres_04_2027():
    # 10.01.2027 + 90 dni = 10.04.2027.
    assert korekty.okres_ulgi_zle_dlugi(date(2027, 1, 10)) == "2027-04"


# --- Koniec okresu korekty środka do 15 000 zł (art. 91 ust. 7c) ---


def test_koniec_okresu_7c_miesieczny_oddany_w_marcu_2026_to_marzec_2027():
    # Oddany w 03.2026: okres rozliczeniowy kończy się 31.03.2026, 12 miesięcy upływa 31.03.2027.
    # Zmiana w 03.2027 jeszcze mieści się w terminie, w 04.2027 już nie.
    assert korekty.ostatni_okres_korekty_7c("2026-03", kwartalny=False, miesiecy=12) == "2027-03"


def test_koniec_okresu_7c_kwartalny_liczy_od_konca_kwartalu():
    # Oddany w 02.2026 przy rozliczeniu kwartalnym: okres to I kwartał, koniec 31.03.2026, więc 2027-03.
    assert korekty.ostatni_okres_korekty_7c("2026-02", kwartalny=True, miesiecy=12) == "2027-03"
    # Oddany w 05.2026: II kwartał, koniec 30.06.2026, więc ostatni okres to 2027-06.
    assert korekty.ostatni_okres_korekty_7c("2026-05", kwartalny=True, miesiecy=12) == "2027-06"


def test_koniec_okresu_7c_przechodzi_przez_koniec_roku():
    # Grudzień 2026 + 12 miesięcy = grudzień 2027. Listopad 2026 + 3 miesiące = luty 2027.
    assert korekty.ostatni_okres_korekty_7c("2026-12", kwartalny=False, miesiecy=12) == "2027-12"
    assert korekty.ostatni_okres_korekty_7c("2026-11", kwartalny=False, miesiecy=3) == "2027-02"
