"""Migracja 0221: podstawa z etatu z kolumny okresu do kartoteki w miesiącach.

Baza dochodzi do stanu sprzed 0221 (wszystkie migracje poza nią, okresy z
wpisaną kolumną `podstawa_er_z_etatu`), potem migracja przenosi wartości do
`podstawa_etatu`. Kolumna w okresie zostaje, bo migracje się nie zmienia.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie


def _baza_przed_0221(tmp_path: Path) -> sqlite3.Connection:
    katalog = tmp_path / "przed0221"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        # Stan sprzed 0221: migracje późniejsze (np. 0227) zależą od tabeli z 0221.
        if plik.stem[:4] < "0221":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0221.db")
    db.migruj(conn, katalog=katalog)
    return conn


def _okres(conn: sqlite3.Connection, uid: int, od: date, do: date | None, etat: str | None) -> int:
    okres_id = podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=od,
        obowiazuje_do=do,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    conn.execute(
        "UPDATE okres_ubezpieczenia SET podstawa_er_z_etatu = ? WHERE id = ?", (etat, okres_id)
    )
    return okres_id


def test_migracja_przenosi_podstawy_z_okresow_do_miesiecznych_okien(tmp_path: Path):
    """Pole z etatu 4 806,00 zł od 07.2026 do 12.2026 i 4 950,00 zł od 01.2027 trwa:
    dwa okna w miesiącach. Okres bez wpisanej podstawy nie daje okna."""
    conn = _baza_przed_0221(tmp_path)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    _okres(conn, uid, date(2025, 1, 1), date(2025, 12, 31), None)
    _okres(conn, uid, date(2026, 7, 1), date(2026, 12, 31), "4806.00")
    _okres(conn, uid, date(2027, 1, 1), None, "4950.00")

    db.migruj(conn)

    okna = conn.execute(
        "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY miesiac_od"
    ).fetchall()
    assert [tuple(w) for w in okna] == [
        (uid, "2026-07", "2026-12", "4806.00"),
        (uid, "2027-01", None, "4950.00"),
    ]
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2026-12"
    ) == Decimal("4806.00")
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2027-01"
    ) == Decimal("4950.00")
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2026-06"
    ) is None
    kolumny = [w[1] for w in conn.execute("PRAGMA table_info(okres_ubezpieczenia)")]
    assert "podstawa_er_z_etatu" in kolumny
    conn.close()


def test_miesiac_wspolny_przy_rownej_kwocie_zostaje_w_pierwszym_oknie(tmp_path: Path):
    """Okres do 15.07.2026 i od 16.07.2026, obie kwoty po 4 666,00 zł. Lipiec ma jedną podstawę, więc zostaje
    w pierwszym oknie (01.2026–07.2026), a drugie zaczyna się od 08.2026. Test pilnuje gałęzi CASE, której
    poprzednie testy nie dotykały."""
    conn = _baza_przed_0221(tmp_path)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    _okres(conn, uid, date(2026, 1, 1), date(2026, 7, 15), "4666.00")
    _okres(conn, uid, date(2026, 7, 16), date(2026, 12, 31), "4666.00")

    db.migruj(conn)

    okna = conn.execute(
        "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY miesiac_od"
    ).fetchall()
    assert [tuple(w) for w in okna] == [
        (uid, "2026-01", "2026-07", "4666.00"),
        (uid, "2026-08", "2026-12", "4666.00"),
    ]
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2026-07"
    ) == Decimal("4666.00")
    conn.close()


def test_miesiac_wspolny_przy_roznej_kwocie_nie_dostaje_okna(tmp_path: Path):
    """Okres do 15.07.2026 po 4 666,00 zł i od 16.07.2026 po 4 806,00 zł. Lipiec ma dwie podstawy, więc nie dostaje
    okna: pierwsze kończy się w czerwcu, drugie zaczyna w sierpniu. Gdyby CASE nie sprawdzał kwoty, lipiec był w obu."""
    conn = _baza_przed_0221(tmp_path)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    _okres(conn, uid, date(2026, 1, 1), date(2026, 7, 15), "4666.00")
    _okres(conn, uid, date(2026, 7, 16), date(2026, 12, 31), "4806.00")

    db.migruj(conn)

    okna = conn.execute(
        "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY miesiac_od"
    ).fetchall()
    assert [tuple(w) for w in okna] == [
        (uid, "2026-01", "2026-06", "4666.00"),
        (uid, "2026-08", "2026-12", "4806.00"),
    ]
    assert podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=uid, miesiac="2026-07"
    ) is None
    conn.close()


def test_okno_podstawy_nie_moze_nachodzic_na_inne_okno_tej_osoby(tmp_path: Path):
    """Trigger 0221: jeden miesiąc ma jedną podstawę. Okno od 10.2026 obok okna
    od 07.2026 do 12.2026 jest odrzucane przez bazę, nie tylko przez usługę."""
    conn = db.polacz(tmp_path / "baza.db")
    db.migruj(conn)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel="90010100016", rola="wlasciciel"
    )
    conn.execute(
        "INSERT INTO podstawa_etatu (ubezpieczony_id, miesiac_od, miesiac_do, kwota) "
        "VALUES (?, '2026-07', '2026-12', '4806.00')",
        (uid,),
    )
    with pytest.raises(sqlite3.IntegrityError, match="nachodzi"):
        conn.execute(
            "INSERT INTO podstawa_etatu (ubezpieczony_id, miesiac_od, miesiac_do, kwota) "
            "VALUES (?, '2026-10', NULL, '5000.00')",
            (uid,),
        )
    conn.close()
