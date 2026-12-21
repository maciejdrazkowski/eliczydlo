"""Nieodliczony VAT importu usług wchodzi do kosztu KPiR albo wartości początkowej środka (C080#1, C215#1).

Oczekiwane kwoty liczone ręcznie: import 10 000 zł netto w PLN, VAT 23 % = 2 300 zł.
  - `brak`: nic nie odliczasz, koszt 10 000 + 2 300 = 12 300 zł;
  - `pojazd-50`: połowa VAT odliczona, koszt 10 000 + 1 150 = 11 150 zł;
  - proporcja 60 %: odliczasz 1 380 zł, koszt 10 000 + 920 = 10 920 zł.
Środek trwały 9 000 zł z `brak`: wartość początkowa 9 000 + 2 070 = 11 070 zł, więc koszt
w KPiR zostaje zerem, a koszt idzie odpisami.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.uslugi import korekty_vat
from tests.conftest import oznacz_profil_vat
from tests.test_zakupy_zagraniczne import (
    _DOSTAWCA_A,
    _IMPORT_10000,
    _dodaj,
    _koszty_kpir,
    cfg,
    conn,
)

_IMPORT_9000_SRODEK = ("2026-09-08", "DA-SRODEK-1", _DOSTAWCA_A, "PLN", "9000.00", None, None, "9000.00", "0")


@pytest.mark.parametrize(
    ("odliczenie", "oczekiwany_koszt"),
    [("brak", "12300.00"), ("pojazd-50", "11150.00")],
)
def test_nieodliczony_vat_importu_wchodzi_do_kosztu_kpir(cfg, conn, odliczenie, oczekiwany_koszt):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie=odliczenie)

    assert _koszty_kpir(conn, wynik.okres) == Decimal(oczekiwany_koszt)
    assert wynik.koszt_pln == Decimal(oczekiwany_koszt)


def test_nieodliczony_vat_przy_proporcji_art90_wchodzi_do_kosztu(cfg, conn, monkeypatch):
    monkeypatch.setattr(
        korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.60"))
    )
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="proporcja-art90")

    assert _koszty_kpir(conn, wynik.okres) == Decimal("10920.00")
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "1380.00")]


def test_srodek_z_importem_brak_idzie_z_vat_do_wartosci_poczatkowej(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(cfg, conn, _IMPORT_9000_SRODEK, odliczenie="brak", srodek_trwaly=True)

    # Wartość początkowa 11 070 zł przekracza 10 000 zł: koszt w KPiR zero, odpisami z ewidencji.
    assert wynik.koszt_pln == Decimal("11070.00")
    assert _koszty_kpir(conn, wynik.okres) == Decimal("0")
