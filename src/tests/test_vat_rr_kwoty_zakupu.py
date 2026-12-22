"""Kwoty zakupu w JPK i w listach zakupów przy fakturach VAT RR po korektach.

Liczby policzone ręcznie. Zakup 500,00 zł netto, VAT 115,00 zł (23 %) z marca 2026, dopisany do P_48 sierpnia
2026 po decyzji z art. 91 ust. 7d ustawy o VAT. Korekta zbiorcza K_45 idzie w okresie dopisania.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.rejestr_vat import model as rv
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow

OKRES_DOPISANIA = "2026-08"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zakup(conn: sqlite3.Connection, *, numer: str, wplyw: str, netto: str, vat: str) -> int:
    """Faktura zakupu z prawem do odliczenia w pełni, zasilona do rejestru zakupu okresu `wplyw`."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, '1112223344', 'Dostawca Sp. z o.o.', ?, ?, ?, ?, ?, ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (
            f"9999999999-{wplyw.replace('-', '')}-{numer.replace('/', '')}-K1",
            numer, NIP_TESTOWY, wplyw, wplyw, wplyw, wplyw, netto, vat,
            str(Decimal(netto) + Decimal(vat)),
        ),
    )
    conn.commit()
    faktura_id = int(cur.lastrowid or 0)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    return faktura_id


def test_zakup_dopisany_do_p48_wchodzi_zbiorczo_w_k45_bez_bledu(conn):
    """Przed poprawką `_vat_zakupu_ujety` wołało `_kwoty_zakupu` bez połączenia i JPK padał TypeError.
    Po poprawce VAT 115,00 zł z marca jest w P_48 sierpnia i w K_45 jako dowód WEW, bez wiersza faktury."""
    z0 = _zakup(conn, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")

    dane = jpk_dane.zbierz(
        conn, OKRES_DOPISANIA, korekty=jpk_dane.KorektyZakupu(dopisane=frozenset({z0})), z_nadwyzka=False
    )

    assert dane.p_48_podatek_naliczony == Decimal("115")
    assert dane.k_45 == Decimal("115")
    korekty = [w for w in dane.zakup if "k_45" in w.kwoty]
    assert len(korekty) == 1
    assert korekty[0].kwoty["k_45"] == Decimal("115")
    assert korekty[0].dokument_zakupu == "WEW"
    assert korekty[0].faktura_zakupu_id is None
