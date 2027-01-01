"""Migracja 0046 — tabela `informacja_pit` (PIT-37).

Sprawdza to, czego nie widać z warstwy usług: że baza sama odmawia
wiersza bez kwoty (NOT NULL, bez wartości domyślnej), że CHECK-i
pilnują słowników, że wyzwalacz stempluje `entity_id`, i że migracja
wchodzi na bazę z danymi sprzed niej bez ich ruszania."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

BADANA = "0046_informacje_pit"

_KOLUMNY = (
    "rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, przychod, "
    "koszty_uzyskania, dochod, zaliczka, skladki_spoleczne"
)
_WIERSZ = (2026, "PIT-11", "Pracodawca", "1111111111", "stosunek_pracy",
           "100.00", "25.00", "75.00", "9.00", "13.71")


def _katalog_przed(tmp_path):
    katalog = tmp_path / "migracje_przed_0046"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < BADANA:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def test_swieza_baza_ma_tabele_i_stempel_podmiotu(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    assert BADANA in db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute(f"INSERT INTO informacja_pit ({_KOLUMNY}) VALUES (?,?,?,?,?,?,?,?,?,?)", _WIERSZ)
    assert conn.execute("SELECT entity_id FROM informacja_pit").fetchone()[0] == NIP_TESTOWY
    conn.close()


@pytest.mark.parametrize(
    "kolumna", ["przychod", "koszty_uzyskania", "dochod", "zaliczka", "skladki_spoleczne"]
)
def test_baza_odmawia_wiersza_bez_kwoty(tmp_path, kolumna):
    conn = db.polacz(tmp_path / "k.db")
    db.migruj(conn)
    kolumny = [k.strip() for k in _KOLUMNY.split(",")]
    indeks = kolumny.index(kolumna)
    bez = [k for k in kolumny if k != kolumna]
    wartosci = [w for i, w in enumerate(_WIERSZ) if i != indeks]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            f"INSERT INTO informacja_pit ({', '.join(bez)}) VALUES ({', '.join('?' * len(bez))})",
            wartosci,
        )
    conn.close()


@pytest.mark.parametrize(
    ("indeks", "wartosc"),
    [
        (1, "PIT-8C"), (4, "dzialalnosc"), (3, "123"), (0, 1999), (5, ""),
        (5, "1.2.34"), (6, "10.00.00"), (8, "9.123"), (9, "-1.00"), (9, "1.2.34"),
        (7, "1-2.34"), (7, "75.00.00"), (7, "-.50"), (7, "--5.00"), (7, "7-5.00"),
    ],
)
def test_check_odrzuca_bledne_wartosci(tmp_path, indeks, wartosc):
    conn = db.polacz(tmp_path / "k.db")
    db.migruj(conn)
    wiersz = list(_WIERSZ)
    wiersz[indeks] = wartosc
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"INSERT INTO informacja_pit ({_KOLUMNY}) VALUES (?,?,?,?,?,?,?,?,?,?)", wiersz)
    conn.close()


@pytest.mark.parametrize("dochod", ["75.00", "-500.00", "0.00", "-0.50"])
def test_check_przyjmuje_dochod_dodatni_zerowy_i_strate(tmp_path, dochod):
    conn = db.polacz(tmp_path / "d.db")
    db.migruj(conn)
    wiersz = list(_WIERSZ)
    wiersz[7] = dochod
    conn.execute(f"INSERT INTO informacja_pit ({_KOLUMNY}) VALUES (?,?,?,?,?,?,?,?,?,?)", wiersz)
    conn.close()


def test_migracja_na_bazie_z_danymi_nie_rusza_istniejacych(tmp_path):
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, _katalog_przed(tmp_path))
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) "
        "VALUES ('zaliczka_pit', '2026-08-20', '2026-07', '100.00')"
    )
    conn.commit()

    assert BADANA in db.migruj(conn)
    assert conn.execute("SELECT COUNT(*) FROM wplata").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 0
    conn.close()
