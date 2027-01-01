"""Przebudowa, która zostawia osierocony wiersz, nie zmienia bazy: tabele, wpis migracji i klucze obce zostają."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)

SCHEMAT = (
    "CREATE TABLE schemat_migracja (numer INTEGER PRIMARY KEY, nazwa TEXT NOT NULL, "
    "sha256 TEXT NOT NULL, zastosowano TEXT NOT NULL) STRICT;\n"
)
RODZIC_I_DZIECKO = (
    "CREATE TABLE rodzic (id INTEGER PRIMARY KEY, nazwa TEXT NOT NULL) STRICT;\n"
    "CREATE TABLE dziecko (id INTEGER PRIMARY KEY, rodzic_id INTEGER NOT NULL REFERENCES rodzic (id)) STRICT;\n"
)
# Przebudowa gubi rodzica o numerze 1, a dziecko dalej na niego wskazuje.
PRZEBUDOWA_Z_OSIEROCONYM = (
    "-- przebudowa\n"
    "CREATE TABLE rodzic_nowa (id INTEGER PRIMARY KEY, nazwa TEXT NOT NULL) STRICT;\n"
    "INSERT INTO rodzic_nowa (id, nazwa) SELECT id, nazwa FROM rodzic WHERE id <> 1;\n"
    "DROP TABLE rodzic;\n"
    "ALTER TABLE rodzic_nowa RENAME TO rodzic;\n"
)


@pytest.fixture
def migracje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    katalog = tmp_path / "migracje"
    katalog.mkdir()
    monkeypatch.setattr(baza, "MIGRACJE_DIR", katalog)
    (katalog / "0001_schemat.sql").write_text(SCHEMAT, encoding="utf-8")
    (katalog / "0002_rodzic.sql").write_text(RODZIC_I_DZIECKO, encoding="utf-8")
    return katalog


def _stan_bazy(conn: sqlite3.Connection) -> tuple[object, ...]:
    schemat = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    rodzic = conn.execute("SELECT id, nazwa FROM rodzic ORDER BY id").fetchall()
    dziecko = conn.execute("SELECT id, rodzic_id FROM dziecko ORDER BY id").fetchall()
    numery = conn.execute("SELECT numer FROM schemat_migracja ORDER BY numer").fetchall()
    return schemat, rodzic, dziecko, numery


def test_przebudowa_z_osieroconym_wierszem_nie_zmienia_bazy(tmp_path: Path, migracje: Path) -> None:
    conn = baza.otworz(tmp_path / "firma.db")
    baza.migruj(conn, teraz=TERAZ)
    conn.execute("INSERT INTO rodzic (id, nazwa) VALUES (1, 'pierwszy'), (2, 'drugi')")
    conn.execute("INSERT INTO dziecko (id, rodzic_id) VALUES (1, 1)")
    przed = _stan_bazy(conn)
    (migracje / "0003_przebudowa.sql").write_text(PRZEBUDOWA_Z_OSIEROCONYM, encoding="utf-8")

    with pytest.raises(sqlite3.IntegrityError, match="zostawia naruszone klucze obce"):
        baza.migruj(conn, teraz=TERAZ)

    assert _stan_bazy(conn) == przed
    assert baza.oczekujace_migracje(conn) == ("0003_przebudowa.sql",)
    assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
