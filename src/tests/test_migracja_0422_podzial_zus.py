"""Migracja 0422: jedna pozycja wyciągu może mieć kilka wpłat, po jednej na rodzaj i okres.

Przelew 2 000,00 zł na rachunek składkowy ZUS to 1 500,00 zł składek społecznych właściciela i 500,00 zł składki
zdrowotnej. Oba wiersze `wplata` wskazują tę samą pozycję wyciągu. Drugi wiersz tego samego rodzaju i okresu
dalej musi być odrzucony, bo to druga wpłata za ten sam przelew."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.core import db
from tests.test_bank_dopasowanie import _dodaj_pozycje, _rachunek_wlasny


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    _rachunek_wlasny(polaczenie, "PL0", "PLN")
    yield polaczenie
    polaczenie.close()


def _wplata(conn, pozycja_id: int, rodzaj: str, kwota: str, okres: str = "2026-11") -> None:
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, wyciag_pozycja_id, pewnosc_uzgodnienia) "
        "VALUES (?, '2026-12-07', ?, ?, ?, 'pewne')",
        (rodzaj, okres, kwota, pozycja_id),
    )


def test_jedna_pozycja_przyjmuje_wplaty_roznych_rodzajow_z_podzialu_zus(conn):
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-2000.00"),
        opis="ZUS składki za 11.2026",
        data_waluty="2026-12-07",
    )
    _wplata(conn, pozycja_id, "skladki_spoleczne_wlasciciela", "1500.00")
    _wplata(conn, pozycja_id, "skladka_zdrowotna", "500.00")
    suma = conn.execute(
        "SELECT COUNT(*), SUM(CAST(kwota AS REAL)) FROM wplata WHERE wyciag_pozycja_id = ?", (pozycja_id,)
    ).fetchone()
    assert tuple(suma) == (2, 2000.0)


def test_druga_wplata_tego_samego_rodzaju_i_okresu_dla_pozycji_jest_odrzucona(conn):
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-2000.00"),
        opis="ZUS składki za 11.2026",
        data_waluty="2026-12-07",
    )
    _wplata(conn, pozycja_id, "skladka_zdrowotna", "500.00")
    with pytest.raises(sqlite3.IntegrityError):
        _wplata(conn, pozycja_id, "skladka_zdrowotna", "500.00")


def test_ten_sam_rodzaj_w_innym_okresie_dla_tej_samej_pozycji_jest_dozwolony(conn):
    pozycja_id = _dodaj_pozycje(
        conn,
        kwota=Decimal("-2000.00"),
        opis="ZUS składki za 11.2026",
        data_waluty="2026-12-07",
    )
    _wplata(conn, pozycja_id, "skladka_zdrowotna", "500.00", okres="2026-11")
    _wplata(conn, pozycja_id, "skladka_zdrowotna", "500.00", okres="2026-12")
    liczba = conn.execute("SELECT COUNT(*) FROM wplata WHERE wyciag_pozycja_id = ?", (pozycja_id,)).fetchone()[0]
    assert liczba == 2


def test_tabela_powiazan_zastepuje_pojedyncze_wplata_id_w_decyzji(conn):
    kolumny = {w[1] for w in conn.execute("PRAGMA table_info(bank_propozycja_decyzja)")}
    assert "wplata_id" not in kolumny and "wplata_utworzona" not in kolumny and "rodzaj_wplaty" not in kolumny
    assert {"pozycja_id", "decyzja", "rodzaj", "okres", "data_wplaty"} <= kolumny
    kolumny_wiazania = {w[1] for w in conn.execute("PRAGMA table_info(bank_propozycja_wplata)")}
    assert {"pozycja_id", "wplata_id", "wplata_utworzona"} <= kolumny_wiazania
