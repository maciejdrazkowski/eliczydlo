"""Tabele rachunków w migracji 0029: nazwy, kontrola schematu, jeden rachunek domyślny i kolumny przy zapłatach."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.silnik.baza import kontrola_schematu
from tests.atrapy.kontekst import baza_testowa

_NOWE = (
    "rachunek_bankowy",
    "kontrahent_sprawdzenie",
    "zawiadomienie_zaw_nr",
    "wyciag",
    "wyciag_pozycja",
    "wyciag_rozjazd_decyzja",
    "wyciag_pozycja_decyzja",
    "wyciag_pozycja_wplata",
    "bank_regula",
)


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return baza_testowa(tmp_path / "tabele.sqlite")


def _wstaw_rachunek(conn: sqlite3.Connection, numer_norm: str, domyslny: int) -> None:
    conn.execute(
        "INSERT INTO rachunek_bankowy (czyj, nazwa, numer, numer_norm, zrodlo, domyslny, utworzono) "
        "VALUES ('wlasny', 'Test', ?, ?, 'recznie', ?, '2027-01-02T10:00:00.000Z')",
        (numer_norm, numer_norm, domyslny),
    )


def test_migracja_tworzy_tabele_rachunkow(conn: sqlite3.Connection) -> None:
    nazwy = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(_NOWE) <= nazwy


def test_kontrola_schematu_nie_zglasza_tabel_rachunkow(conn: sqlite3.Connection) -> None:
    uwagi = kontrola_schematu.sprawdz(conn)
    assert [u for u in uwagi if any(nazwa in u for nazwa in (*_NOWE, "zaplata", "wplata"))] == []


def test_drugi_rachunek_domyslny_odrzuca_baza(conn: sqlite3.Connection) -> None:
    _wstaw_rachunek(conn, "96123456780000000000000001", 1)
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw_rachunek(conn, "62876543210000000000000002", 1)


def test_numer_rachunku_jest_unikalny(conn: sqlite3.Connection) -> None:
    _wstaw_rachunek(conn, "96123456780000000000000001", 0)
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw_rachunek(conn, "96123456780000000000000001", 0)


def test_zaplata_i_wplata_maja_kolumny_wyciagu(conn: sqlite3.Connection) -> None:
    kolumny_zaplaty = {w[1] for w in conn.execute("PRAGMA table_info(zaplata)")}
    kolumny_wplaty = {w[1] for w in conn.execute("PRAGMA table_info(wplata)")}
    assert {"wyciag_pozycja_id", "wyciag_kwota_wal"} <= kolumny_zaplaty
    assert {"wyciag_pozycja_id", "pewnosc"} <= kolumny_wplaty


def test_wyciag_nie_ma_dwoch_takich_skrotow(conn: sqlite3.Connection) -> None:
    wiersz = "INSERT INTO wyciag (rachunek, format, nazwa_pliku, skrot, utworzono) VALUES (?, 'mt940', 'a.sta', ?, 'x')"
    conn.execute(wiersz, ("96123456780000000000000001", "skrot-1"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(wiersz, ("96123456780000000000000001", "skrot-1"))


def test_wyciag_pozycja_ma_unikalny_skrot_i_dzien(conn: sqlite3.Connection) -> None:
    wiersz = (
        "INSERT INTO wyciag_pozycja (rachunek, data_waluty, kwota_wal, opis, skrot, utworzono) "
        "VALUES (?, '2027-01-02', '10.00', 'Przelew testowy', ?, 'x')"
    )
    conn.execute(wiersz, ("96123456780000000000000001", "skrot-p1"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(wiersz, ("96123456780000000000000001", "skrot-p1"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO wyciag_pozycja (rachunek, data_waluty, kwota_wal, opis, skrot, utworzono) "
            "VALUES (?, '2027-02-30', '10.00', 'Zła data', 'skrot-p2', 'x')",
            ("96123456780000000000000001",),
        )
