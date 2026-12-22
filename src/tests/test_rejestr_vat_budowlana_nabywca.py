"""Usługa budowlana a okres w rejestrze sprzedaży (art. 19a ust. 5 pkt 3 i art. 106b ust. 1 ustawy o VAT).

Okres z daty wystawienia dotyczy tylko faktur z art. 106b ust. 1, czyli sprzedaży na rzecz podatnika albo
osoby prawnej niebędącej podatnikiem (NIP, VAT UE albo identyfikator spoza UE: `nr_id`). Konsument bez
identyfikatora (`brak_id`) dostaje zasadę ogólną z art. 19a ust. 1: moment wykonania.

Liczby ręcznie: wykonanie 28.11.2026, wystawienie 10.12.2026 (faktura na żądanie). Zasada ogólna daje
listopad 2026. Reguła budowlana dałaby min(10.12, 28.11 + 30 dni = 28.12) = 10.12, czyli grudzień.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import zwolnienie_vat


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura_budowlana(
    conn: sqlite3.Connection,
    *,
    nabywca_nip: str,
    nabywca_rodzaj_id: str,
    numer: str = "FV/2026/12",
    rok: int = 2026,
    nr_w_roku: int = 12,
    data_wystawienia: str = "2026-12-10",
    data_sprzedazy: str = "2026-11-28",
    kod_kraju: str = "PL",
) -> int:
    """Krajowa faktura za usługę budowlaną: netto 1000,00 zł, VAT 23% 230,00 zł, brutto 1230,00 zł."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            nabywca_kod_kraju, nabywca_rodzaj_id, usluga_budowlana
        ) VALUES (
            ?, ?, ?, ?, ?,
            '1122003017', ?, 'Anna Nowak', 'ul. Lipowa 2, Kraków',
            'vat', '1000.00', '230.00', '1230.00', 'przyjeta', NULL, 'FV',
            ?, ?, 1
        )
        """,
        (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            nabywca_nip, kod_kraju, nabywca_rodzaj_id,
        ),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Remont łazienki', '1', 'usł', '1000.00', '1000.00',
                  '23', '230.00', '1230.00')
        """,
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def _okres(conn: sqlite3.Connection, faktura_id: int) -> str:
    return conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0]


def test_konsument_bez_id_po_remoncie_idzie_w_miesiacu_wykonania(conn):
    # Osoba prywatna bez identyfikatora nie jest podatnikiem: zasada ogólna, okres listopad 2026.
    faktura_id = _faktura_budowlana(conn, nabywca_nip="", nabywca_rodzaj_id="brak_id")

    rv.zasilanie_sprzedaz(conn, faktura_id)

    assert _okres(conn, faktura_id) == "2026-11"


def test_nabywca_z_nip_po_remoncie_idzie_w_miesiacu_wystawienia(conn):
    # Ten sam dokument na rzecz podatnika (NIP): reguła budowlana obowiązuje, okres to dzień wystawienia, grudzień.
    faktura_id = _faktura_budowlana(conn, nabywca_nip="1111111111", nabywca_rodzaj_id="nip")

    rv.zasilanie_sprzedaz(conn, faktura_id)

    assert _okres(conn, faktura_id) == "2026-12"


def test_nabywca_spoza_ue_z_identyfikatorem_po_remoncie_idzie_w_miesiacu_wystawienia(conn):
    # Firma z Wielkiej Brytanii (`nr_id`) jest podatnikiem, więc reguła budowlana obowiązuje.
    # Ręcznie: wykonanie 28.11, wystawienie 10.12, termin 28.11 + 30 dni = 28.12, więc obowiązek 10.12.2026 (grudzień).
    # Bez poprawki `nr_id` wyłączał regułę i okres wypadał w listopadzie.
    faktura_id = _faktura_budowlana(
        conn, nabywca_nip="GB123456789", nabywca_rodzaj_id="nr_id", kod_kraju="GB"
    )

    rv.zasilanie_sprzedaz(conn, faktura_id)

    assert _okres(conn, faktura_id) == "2026-12"


def test_konsument_remont_z_konca_roku_liczy_sie_do_roku_wykonania(conn):
    # Remont dla osoby prywatnej (`brak_id`) wykonany 28.12.2026, faktura 5.01.2027. Konsument nie wchodzi w regułę
    # budowlaną, więc obowiązek to 28.12.2026 i okres grudzień 2026, nie styczeń 2027.
    faktura_id = _faktura_budowlana(
        conn,
        nabywca_nip="",
        nabywca_rodzaj_id="brak_id",
        numer="FV/2027/1",
        rok=2027,
        nr_w_roku=1,
        data_wystawienia="2027-01-05",
        data_sprzedazy="2026-12-28",
    )

    rv.zasilanie_sprzedaz(conn, faktura_id)

    assert _okres(conn, faktura_id) == "2026-12"


def test_limit_zwolnienia_liczy_remont_konsumenta_w_dniu_wykonania(conn):
    # Ta sama faktura co wyżej, w limicie zwolnienia 2026: dzień obowiązku 28.12.2026, a nie 5.01.2027.
    # Bez poprawki `zwolnienie_vat` przekazywał regułę budowlaną konsumentowi i dzień wypadał w 2027.
    faktura_id = _faktura_budowlana(
        conn,
        nabywca_nip="",
        nabywca_rodzaj_id="brak_id",
        numer="FV/2027/1",
        rok=2027,
        nr_w_roku=1,
        data_wystawienia="2027-01-05",
        data_sprzedazy="2026-12-28",
    )

    rv.zasilanie_sprzedaz(conn, faktura_id)

    wiersze = zwolnienie_vat._wiersze_roku(conn, 2026)
    assert [(w.dzien, w.netto) for w in wiersze] == [(date(2026, 12, 28), Decimal("1000.00"))]
