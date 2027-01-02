"""Zapis VAT z pozycją bez kolumny `kwota_gr` (oznaczenia) przechodzi zatwierdzenie i storno.

Prawdziwe migracje 0001 do 0008 w bazie w pamięci. Tabele faktur zakłada test, bo
klucze obce `vat_wpis` wskazują je, a moduł faktur powstaje w osobnym kroku.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
CZAS = "2027-01-05T10:00:00.000Z"
STORNO_NIEZGODNE = "baza.storno_niezgodne"
OSTATNIA_MIGRACJA = 8


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    # Kopia migracji 0001 do 0008, żeby późniejsze pliki innych modułów nie wchodziły do testu.
    katalog = tmp_path / "migracje"
    katalog.mkdir()
    for plik in baza.MIGRACJE_DIR.glob("*.sql"):
        if int(plik.name[:4]) <= OSTATNIA_MIGRACJA:
            shutil.copy(plik, katalog / plik.name)
    monkeypatch.setattr(baza, "MIGRACJE_DIR", katalog)
    polaczenie = sqlite3.connect(":memory:", isolation_level=None)
    polaczenie.execute("PRAGMA foreign_keys = ON")
    baza.migruj(polaczenie, teraz=TERAZ)
    polaczenie.execute("CREATE TABLE faktura_sprzedazy (id INTEGER PRIMARY KEY) STRICT")
    polaczenie.execute("CREATE TABLE faktura_zakupu (id INTEGER PRIMARY KEY) STRICT")
    return polaczenie


def _zapis_roboczy(conn: sqlite3.Connection, *, rodzaj_zapisu: str, koryguje_id: int | None) -> int:
    powod = None if koryguje_id is None else "Pomyłka w kwocie"
    conn.execute(
        "INSERT INTO vat_wpis (rodzaj, okres, dowod, data_wystawienia, off, bfk, kasowa, tp,"
        " waluta, rodzaj_zapisu, koryguje_id, powod_korekty, utworzono)"
        " VALUES ('sprzedaz', '2027-01', 'FV/1/2027', '2027-01-05', 0, 0, 0, 0, 'PLN', ?, ?, ?, ?)",
        (rodzaj_zapisu, koryguje_id, powod, CZAS),
    )
    (wpis_id,) = conn.execute("SELECT last_insert_rowid()").fetchone()
    return int(wpis_id)


def _pozycje(conn: sqlite3.Connection, wpis_id: int, podstawa: int, podatek: int) -> None:
    # Dwie pozycje z kwotą i jedna bez kwoty: tylko kwoty wchodzą do sumy storna.
    conn.execute(
        "INSERT INTO vat_wpis_kwota (wpis_id, pole, kwota_gr, utworzono) VALUES (?, 'podstawa', ?, ?)",
        (wpis_id, podstawa, CZAS),
    )
    conn.execute(
        "INSERT INTO vat_wpis_kwota (wpis_id, pole, kwota_gr, utworzono) VALUES (?, 'podatek', ?, ?)",
        (wpis_id, podatek, CZAS),
    )
    conn.execute(
        "INSERT INTO vat_wpis_oznaczenie (wpis_id, kod, utworzono) VALUES (?, 'K_20', ?)",
        (wpis_id, CZAS),
    )


def _oznaczenie(conn: sqlite3.Connection, wpis_id: int, kod: str) -> None:
    conn.execute(
        "INSERT INTO vat_wpis_oznaczenie (wpis_id, kod, utworzono) VALUES (?, ?, ?)",
        (wpis_id, kod, CZAS),
    )


def _zatwierdz(conn: sqlite3.Connection, wpis_id: int) -> None:
    conn.execute("UPDATE vat_wpis SET zatwierdzono = ? WHERE id = ?", (CZAS, wpis_id))


def test_zapis_z_kwotami_i_oznaczeniem_zatwierdza_sie(conn: sqlite3.Connection) -> None:
    wpis_id = _zapis_roboczy(conn, rodzaj_zapisu="pierwotny", koryguje_id=None)
    _pozycje(conn, wpis_id, podstawa=10000, podatek=2300)
    _zatwierdz(conn, wpis_id)
    (zatwierdzono,) = conn.execute("SELECT zatwierdzono FROM vat_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert zatwierdzono == CZAS


def test_storno_z_kwotami_i_oznaczeniem_znosi_zapis_do_zera(conn: sqlite3.Connection) -> None:
    wpis_id = _zapis_roboczy(conn, rodzaj_zapisu="pierwotny", koryguje_id=None)
    _pozycje(conn, wpis_id, podstawa=10000, podatek=2300)
    _zatwierdz(conn, wpis_id)
    storno_id = _zapis_roboczy(conn, rodzaj_zapisu="storno", koryguje_id=wpis_id)
    _pozycje(conn, storno_id, podstawa=-10000, podatek=-2300)
    _zatwierdz(conn, storno_id)
    (zatwierdzono,) = conn.execute("SELECT zatwierdzono FROM vat_wpis WHERE id = ?", (storno_id,)).fetchone()
    assert zatwierdzono == CZAS


def test_storno_z_nieznoszaca_kwoty_podatku_odrzucone(conn: sqlite3.Connection) -> None:
    # Sprawdzenie kwot zostaje: pomijanie oznaczeń nie może przepuścić storna, które nie znosi podatku.
    wpis_id = _zapis_roboczy(conn, rodzaj_zapisu="pierwotny", koryguje_id=None)
    _pozycje(conn, wpis_id, podstawa=10000, podatek=2300)
    _zatwierdz(conn, wpis_id)
    storno_id = _zapis_roboczy(conn, rodzaj_zapisu="storno", koryguje_id=wpis_id)
    _pozycje(conn, storno_id, podstawa=-10000, podatek=-2000)
    with pytest.raises(sqlite3.IntegrityError, match=STORNO_NIEZGODNE):
        _zatwierdz(conn, storno_id)


def test_storno_zapisu_z_samymi_oznaczeniami_przechodzi(conn: sqlite3.Connection) -> None:
    # Bez pozycji z kwotą storno nie ma sumy do sprawdzenia, wystarczy że odwraca zapis.
    wpis_id = _zapis_roboczy(conn, rodzaj_zapisu="pierwotny", koryguje_id=None)
    _oznaczenie(conn, wpis_id, "K_20")
    _zatwierdz(conn, wpis_id)
    storno_id = _zapis_roboczy(conn, rodzaj_zapisu="storno", koryguje_id=wpis_id)
    _oznaczenie(conn, storno_id, "K_20")
    _zatwierdz(conn, storno_id)
    (zatwierdzono,) = conn.execute("SELECT zatwierdzono FROM vat_wpis WHERE id = ?", (storno_id,)).fetchone()
    assert zatwierdzono == CZAS
