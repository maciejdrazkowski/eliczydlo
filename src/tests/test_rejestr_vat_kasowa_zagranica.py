"""Rejestr VAT przy metodzie kasowej dla WDT i nabywcy spoza wykazu NIP (art. 21 ust. 1 i 6 pkt 2 lit. b
ustawy o VAT).

Rejestr zasila się po wysyłce do KSeF, więc to, co wystawienie przepuściło, rejestr musi przyjąć bez odmowy.
Liczby policzone ręcznie: WDT 10 000,00 zł netto (K_21), nr_id 1 000,00 zł netto i VAT 23 % = 230,00 zł (K_19, K_20).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import db
from eliczydlo.podatki import profil
from eliczydlo.rejestr_vat import model as rv


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil_kasowy(conn: sqlite3.Connection) -> None:
    # Kwartalny profil z metodą kasową od 1.01.2026: od tego dnia rejestr uznaje fakturę za kasową,
    # jeśli nie wyłącza jej rodzaj sprzedaży.
    profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        metoda_kasowa=True,
    )
    conn.commit()


def _faktura(
    conn: sqlite3.Connection,
    *,
    data_sprzedazy: str,
    data_wystawienia: str,
    nabywca_rodzaj_id: str,
    nabywca_nip: str,
    kod_kraju: str,
    stawka: str,
    netto: str,
    vat: str,
    brutto: str,
) -> int:
    """Faktura w PLN z jedną pozycją, zapisana tak, jak robi to `faktury.wystaw` (migracja 0065)."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            waluta, kurs_nbp, nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            'FV/2026/6', 2026, 6, ?, ?,
            '1122003017', ?, 'Kontrahent zagraniczny', 'Adres 1',
            'vat', ?, ?, ?, 'przyjeta', NULL, 'FV',
            'PLN', NULL, ?, ?
        )
        """,
        (data_wystawienia, data_sprzedazy, nabywca_nip, netto, vat, brutto, kod_kraju, nabywca_rodzaj_id),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa', '1', 'szt', ?, ?, ?, ?, ?)
        """,
        (faktura_id, netto, netto, stawka, vat, brutto),
    )
    conn.commit()
    return faktura_id


def _wiersz(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()


def test_wdt_na_kasowym_profilu_idzie_zwykla_droga_z_kasowa_zero(conn):
    # WDT 10 000,00 zł, dostawa 29.06.2026, faktura 03.07.2026. Obowiązek z art. 20 ust. 1 to 03.07
    # (przed 15.07), więc okres 2026-07. Kasowa dałaby okres dostawy 2026-06 i wymagała odpowiedzi
    # wykazu dla nabywcy z numerem VAT UE, której program nie ma.
    _profil_kasowy(conn)
    faktura_id = _faktura(
        conn,
        data_sprzedazy="2026-06-29",
        data_wystawienia="2026-07-03",
        nabywca_rodzaj_id="vat_ue",
        nabywca_nip="DE123456789",
        kod_kraju="DE",
        stawka="0 WDT",
        netto="10000.00",
        vat="0.00",
        brutto="10000.00",
    )

    rv.zasilanie_sprzedaz(conn, faktura_id)

    wiersz = _wiersz(conn, faktura_id)
    assert wiersz["kasowa"] == 0
    assert wiersz["nabywca_czynny"] is None
    assert wiersz["okres"] == "2026-07"
    assert Decimal(wiersz["k_21"]) == Decimal("10000.00")


def test_nabywca_nr_id_na_kasowym_profilu_ma_nabywca_czynny_zero(conn):
    # Nabywca z nr_id nie ma numeru NIP ani wpisu w wykazie, więc stosuje się art. 21 ust. 1 pkt 2
    # (180 dni od wykonania): nabywca_czynny = 0 bez pytania wykazu. Okres z dnia wykonania: 2026-06.
    _profil_kasowy(conn)
    faktura_id = _faktura(
        conn,
        data_sprzedazy="2026-06-10",
        data_wystawienia="2026-06-12",
        nabywca_rodzaj_id="nr_id",
        nabywca_nip="UA1234567890",
        kod_kraju="UA",
        stawka="23",
        netto="1000.00",
        vat="230.00",
        brutto="1230.00",
    )

    rv.zasilanie_sprzedaz(conn, faktura_id)

    wiersz = _wiersz(conn, faktura_id)
    assert wiersz["kasowa"] == 1
    assert wiersz["nabywca_czynny"] == 0
    assert wiersz["okres"] == "2026-06"
    assert Decimal(wiersz["k_19"]) == Decimal("1000.00")
    assert Decimal(wiersz["k_20"]) == Decimal("230.00")


def test_nabywca_nip_bez_odpowiedzi_wykazu_odmawia_przed_zapisem(conn):
    # Krajowy nabywca z NIP zależy od wykazu na dzień dostawy. Bez odpowiedzi rejestr odmawia i nie
    # zapisuje wiersza, bo termin 180 dni nie jest znany.
    _profil_kasowy(conn)
    faktura_id = _faktura(
        conn,
        data_sprzedazy="2026-06-10",
        data_wystawienia="2026-06-12",
        nabywca_rodzaj_id="nip",
        nabywca_nip="1234563218",
        kod_kraju="PL",
        stawka="23",
        netto="1000.00",
        vat="230.00",
        brutto="1230.00",
    )

    with pytest.raises(VatJpkError) as blad:
        rv.zasilanie_sprzedaz(conn, faktura_id)

    assert blad.value.kod == "rejestr_vat.kasowa_nabywca_nieznany"
    assert conn.execute(
        "SELECT COUNT(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 0
