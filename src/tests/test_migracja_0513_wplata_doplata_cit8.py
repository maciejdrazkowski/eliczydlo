"""Migracja 0513: `wplata.rodzaj` dopuszcza `doplata_cit8` i `odsetki_zaliczek_cit`. Tabela jest przebudowywana,
więc sprawdzamy, że wiersze, ich `id`, indeksy i wyzwalacze przeżywają przebudowę."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db
from tests.conftest import oznacz_podmiot


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    """Katalog z migracjami o numerze nie większym niż `ostatnia` (numer to pierwsze cztery znaki nazwy)."""
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _wiersze(conn: sqlite3.Connection) -> list[tuple]:
    return [
        tuple(w)
        for w in conn.execute("SELECT id, rodzaj, data_wplaty, okres, kwota FROM wplata ORDER BY id").fetchall()
    ]


def test_migracja_0513_zachowuje_wiersze_i_przyjmuje_nowe_rodzaje(tmp_path):
    # Wpłaty sprzed 0513 (zaliczka CIT i odsetki PIT) mają te same id i kwoty po przebudowie tabeli. Nowe rodzaje
    # przechodzą CHECK, a rodzaj spoza listy dostaje odmowę bazy.
    conn = db.polacz(tmp_path / "baza.db")
    db.migruj(conn, katalog=_migracje_do(tmp_path, "0494"))
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('zaliczka_cit', '2026-03-20', '2026-03', '10000.00')"
    )
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) "
        "VALUES ('odsetki_zaliczek_pit', '2027-01-15', '2026-12', '45.00')"
    )
    conn.commit()
    przed = _wiersze(conn)

    db.migruj(conn)

    assert _wiersze(conn) == przed
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('doplata_cit8', '2027-04-30', '2026-06', '1200.00')"
    )
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) "
        "VALUES ('odsetki_zaliczek_cit', '2027-05-05', '2026-06', '80.50')"
    )
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('doplata_cit7', '2027-04-30', '2026-06', '1')"
        )


def test_migracja_0513_zostawia_indeksy_i_wyzwalacz_znacznika(tmp_path):
    # Po przebudowie tabeli indeksy z 0483 i wyzwalacz `trg_wplata_entity_id` istnieją i działają. Pusty znacznik
    # dostaje identyfikator podmiotu, jak przed migracją.
    conn = db.polacz(tmp_path / "baza.db")
    db.migruj(conn)

    indeksy = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'wplata'")}
    wyzwalacze = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'wplata'")}
    assert {
        "idx_wplata_rodzaj_data",
        "idx_wplata_rodzaj_okres",
        "uq_wplata_wyciag_pozycja_rodzaj_okres",
        "idx_wplata_dokument",
    } <= indeksy
    assert "trg_wplata_entity_id" in wyzwalacze

    oznacz_podmiot(conn)
    entity_id = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('doplata_cit8', '2027-04-30', '2026-06', '1')"
    )
    conn.commit()
    assert conn.execute("SELECT entity_id FROM wplata WHERE rodzaj = 'doplata_cit8'").fetchone()[0] == entity_id
