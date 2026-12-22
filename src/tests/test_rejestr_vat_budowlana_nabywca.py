"""Usługa budowlana a okres w rejestrze sprzedaży (art. 19a ust. 5 pkt 3 i art. 106b ust. 1 ustawy o VAT).

Okres z daty wystawienia dotyczy tylko faktur z art. 106b ust. 1, czyli sprzedaży na rzecz podatnika albo
osoby prawnej niebędącej podatnikiem (NIP albo VAT UE). Konsument bez identyfikatora dostaje zasadę ogólną
z art. 19a ust. 1: moment wykonania.

Liczby ręcznie: wykonanie 28.11.2026, wystawienie 10.12.2026 (faktura na żądanie). Zasada ogólna daje
listopad 2026. Reguła budowlana dałaby min(10.12, 28.11 + 30 dni = 28.12) = 10.12, czyli grudzień.
"""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura_budowlana(conn: sqlite3.Connection, *, nabywca_nip: str, nabywca_rodzaj_id: str) -> int:
    """Krajowa faktura za usługę budowlaną: netto 1000,00 zł, VAT 23% 230,00 zł, brutto 1230,00 zł."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            nabywca_kod_kraju, nabywca_rodzaj_id, usluga_budowlana
        ) VALUES (
            'FV/2026/12', 2026, 12, '2026-12-10', '2026-11-28',
            '1122003017', ?, 'Anna Nowak', 'ul. Lipowa 2, Kraków',
            'vat', '1000.00', '230.00', '1230.00', 'przyjeta', NULL, 'FV',
            'PL', ?, 1
        )
        """,
        (nabywca_nip, nabywca_rodzaj_id),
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
