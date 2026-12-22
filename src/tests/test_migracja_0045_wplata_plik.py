"""Migracja 0045 — `wplata.dokument_id`, plik potwierdzenia przelewu
.

Sprawdza to, czego nie sprawdzi test usługi: że migracja podnosi bazę
z WIERSZAMI wpłat sprzed niej (kolumna NULL, kwoty nietknięte), że
klucz obcy pilnuje wskazania na `dokument` i że znacznik podmiotu z
migracji 0016 nadal działa na rozszerzonej tabeli."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db

BADANA = "0045_wplata_plik"

_NIP = "1122003017"


def _katalog_do(numer: str, tmp_path):
    # `numer` to czterocyfrowy numer migracji: katalog ma wszystkie migracje o mniejszym numerze. Porównanie
    # całych nazw wpuszczałoby `0044_...` do katalogu „do 0044”, a tego nie chcemy.
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _wplata(conn):
    return conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) "
        "VALUES ('zaliczka_pit', '2026-08-20', '2026-07', '1234.56')"
    ).lastrowid


def test_swieza_baza_ma_kolumne_dokument_id(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    assert BADANA in db.migruj(conn)
    assert "dokument_id" in {k[1] for k in conn.execute("PRAGMA table_info(wplata)")}
    conn.close()


def test_wplata_sprzed_migracji_przezywa_z_pustym_dokumentem(tmp_path):
    katalog = _katalog_do("0044", tmp_path)
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=katalog)
    id_wplaty = _wplata(conn)
    conn.commit()
    assert "dokument_id" not in {k[1] for k in conn.execute("PRAGMA table_info(wplata)")}

    assert BADANA in db.migruj(conn)

    wiersz = conn.execute(
        "SELECT kwota, dokument_id FROM wplata WHERE id = ?", (id_wplaty,)
    ).fetchone()
    assert tuple(wiersz) == ("1234.56", None)
    conn.close()


def test_klucz_obcy_odrzuca_nieistniejacy_dokument(tmp_path):
    conn = db.polacz(tmp_path / "fk.db")
    db.migruj(conn)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    id_wplaty = _wplata(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE wplata SET dokument_id = 9999 WHERE id = ?", (id_wplaty,))
    conn.close()


def test_wplata_wskazuje_istniejacy_dokument(tmp_path):
    conn = db.polacz(tmp_path / "ok.db")
    db.migruj(conn)
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo) "
        "VALUES ('inny', 'dane/zalaczniki/x.pdf', 'recznie')"
    ).lastrowid
    id_wplaty = _wplata(conn)
    conn.execute("UPDATE wplata SET dokument_id = ? WHERE id = ?", (dokument_id, id_wplaty))
    assert conn.execute(
        "SELECT dokument_id FROM wplata WHERE id = ?", (id_wplaty,)
    ).fetchone()[0] == dokument_id
    conn.close()


def test_trigger_znakowania_podmiotu_dziala_po_migracji(tmp_path):
    conn = db.polacz(tmp_path / "t.db")
    db.migruj(conn)
    conn.execute(
        "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, 'Testowa')",
        (_NIP,),
    )
    id_wplaty = _wplata(conn)
    assert conn.execute(
        "SELECT entity_id FROM wplata WHERE id = ?", (id_wplaty,)
    ).fetchone()[0] == _NIP
    conn.close()
