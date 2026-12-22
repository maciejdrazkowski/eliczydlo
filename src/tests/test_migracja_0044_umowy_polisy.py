"""Migracja 0044 — rejestr umów i polis.

Sprawdza to, czego nie sprawdzi test usługi: ograniczenia samej tabeli
(umowa bez daty musi być jawnie bezterminowa), znacznik podmiotu z
triggera i to, że migracja podnosi bazę sprzed niej bez utraty danych."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db

BADANA = "0044_umowy_polisy"

_NIP = "1122003017"


def _katalog_do(numer: str, tmp_path):
    # `numer` to czterocyfrowy numer migracji: katalog ma wszystkie migracje o mniejszym numerze. Porównanie
    # całych nazw wpuszczałoby `0042_v_zlozenie_tylko_prod` do katalogu „do 0042”, a tego nie chcemy.
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _wstaw(conn, **pola):
    wartosci = {
        "rodzaj": "polisa",
        "nazwa": "OC działalności",
        "data_wygasniecia": "2027-03-31",
        "bezterminowa": 0,
    }
    wartosci.update(pola)
    kolumny = ", ".join(wartosci)
    znaki = ", ".join("?" for _ in wartosci)
    return conn.execute(
        f"INSERT INTO umowa ({kolumny}) VALUES ({znaki})", tuple(wartosci.values())
    )


def test_swieza_baza_ma_tabele_umowa(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    assert BADANA in db.migruj(conn)
    kolumny = {k[1] for k in conn.execute("PRAGMA table_info(umowa)")}
    assert {
        "rodzaj", "nazwa", "data_wygasniecia", "bezterminowa", "dokument_id", "entity_id"
    } <= kolumny
    conn.close()


def test_baza_sprzed_migracji_podnosi_sie_i_zostaje_nietknieta(tmp_path):
    katalog = _katalog_do("0042", tmp_path)
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=katalog)
    tabele = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "umowa" not in tabele
    # Wiersz z wypełnionymi kolumnami, bo sam licznik 0 == 0 nic nie dowodzi.
    kursor = conn.execute(
        "INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256, sciezka, zrodlo) "
        "VALUES ('faktura_zakupu', 'FZ/2026/0001', '1111111111', '2026-03-10', 'hash-zachowaj', 'zachowaj.pdf', 'recznie')"
    )
    conn.commit()
    dokument_id = kursor.lastrowid
    kolumny = "rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256, sciezka, zrodlo"
    przed = tuple(conn.execute(f"SELECT {kolumny} FROM dokument WHERE id = ?", (dokument_id,)).fetchone())

    zastosowane = db.migruj(conn)

    assert BADANA in zastosowane
    assert tuple(conn.execute(f"SELECT {kolumny} FROM dokument WHERE id = ?", (dokument_id,)).fetchone()) == przed
    assert przed[0] == "faktura_zakupu"
    conn.close()


def test_umowa_z_data_i_bezterminowa_przechodza(tmp_path):
    conn = db.polacz(tmp_path / "a.db")
    db.migruj(conn)
    _wstaw(conn)
    _wstaw(conn, nazwa="Najem", data_wygasniecia=None, bezterminowa=1, rodzaj="umowa")
    assert conn.execute("SELECT count(*) FROM umowa").fetchone()[0] == 2
    conn.close()


@pytest.mark.parametrize(
    "pola",
    [
        {"data_wygasniecia": None, "bezterminowa": 0},  # brak daty bez znacznika
        {"data_wygasniecia": "2027-03-31", "bezterminowa": 1},  # data i bezterminowa naraz
        {"rodzaj": "ubezpieczenie"},
        {"nazwa": "   "},
        {"data_wygasniecia": "31.03.2027"},
    ],
)
def test_ograniczenia_tabeli_odrzucaja_niepelne_wiersze(tmp_path, pola):
    conn = db.polacz(tmp_path / "b.db")
    db.migruj(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(conn, **pola)
    conn.close()


def test_trigger_znakuje_podmiot(tmp_path):
    conn = db.polacz(tmp_path / "c.db")
    db.migruj(conn)
    conn.execute(
        "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, 'Testowa')",
        (_NIP,),
    )
    _wstaw(conn)
    assert conn.execute("SELECT entity_id FROM umowa").fetchone()[0] == _NIP
    conn.close()
