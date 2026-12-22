"""Faktura sprzedaży wystawiona offline dostaje numer KSeF dosyłką.

Rejestr VAT zapisuje wiersz z chwili zasilenia, więc jego `nr_ksef` zostaje pusty. JPK
ma brać numer z faktury: po dosyłce wiersz idzie z NrKSeF, a bez dosyłki znacznik z przypadku
trybu offline: awaria to OFF, offline24 bez przypadku to DI.
"""

from __future__ import annotations

from eliczydlo.core import db
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.rejestr_vat import model as rv
import pytest

from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

NR_KSEF = "1234567890-20260901-ABCDEF123456-A1"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_dosylka_numeru_ksef_trafia_do_jpk_zamiast_off(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, status="offline", nr_ksef=None, data="2026-09-05")
    rv.zasilanie_sprzedaz(conn, faktura_id)
    # Dosyłka: KSeF nadaje numer i program zapisuje go na fakturze. Wiersz rejestru zostaje
    # z chwili zasilenia, więc numer musi być brany z faktury, a nie z migawki.
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', nr_ksef = ? WHERE id = ?",
        (NR_KSEF, faktura_id),
    )
    conn.commit()

    wiersze = jpk_dane.zbierz(conn, "2026-09").sprzedaz

    assert len(wiersze) == 1
    assert wiersze[0].nr_ksef == NR_KSEF


def test_faktura_offline24_bez_dosylki_idzie_z_znacznikiem_di(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, status="offline", nr_ksef=None, data="2026-09-05")
    rv.zasilanie_sprzedaz(conn, faktura_id)

    wiersze = jpk_dane.zbierz(conn, "2026-09").sprzedaz

    assert len(wiersze) == 1
    assert wiersze[0].nr_ksef is None
    assert wiersze[0].znacznik == "DI"


def test_faktura_offline_w_awarii_bez_dosylki_idzie_z_off(conn):
    faktura_id = _dodaj_fakture_sprzedazy(conn, status="offline", nr_ksef=None, data="2026-09-05")
    conn.execute("UPDATE faktura_sprzedazy SET offline_przypadek = 'awaria' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)

    wiersze = jpk_dane.zbierz(conn, "2026-09").sprzedaz

    assert len(wiersze) == 1
    assert wiersze[0].nr_ksef is None
    assert wiersze[0].znacznik == "OFF"
