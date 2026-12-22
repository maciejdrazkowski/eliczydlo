"""Migracja 0372 a strażnik `zly_dlug_cit` (0196, odtworzony w 0310).

Strażnik odrzucał każdy UPDATE. Migracja 0372 uzupełnia znacznik podmiotu zarówno
przez wyzwalacz `AFTER INSERT`, jak i przy wierszach sprzed migracji, a obie ścieżki
robią UPDATE `entity_id`. Bez wyjątku w strażniku baza ze starym pustym znacznikiem
nie przechodziła migracji. Testy sprawdzają skutek w bazie: znacznik dostaje NIP,
kwota i powiązania wpisu zostają, a poza znacznikiem każdy UPDATE dalej jest odrzucany.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db

_NIP = "1122003017"
_KOMUNIKAT = "Wpis ulgi na złe długi"
_WIERSZ_DZIEN_90 = (
    "INSERT INTO zly_dlug_cit (id, rozrachunek_id, etap, roznica_id, data_ujecia, entity_id,"
    " rozliczenie_id, podstawa_grosze, granica_rozliczenia_id)"
    " VALUES (1, 1, 'dzien_90', 1, '2026-04-01', ?, NULL, 150000, 0)"
)


def _migracje_przed_0372(tmp_path: Path) -> Path:
    katalog = tmp_path / "migracje_przed_0372"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0372":
            shutil.copy(plik, katalog / plik.name)
    return katalog


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "nowa.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _podmiot(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, 'Testowa')",
        (_NIP,),
    )


def test_stara_baza_z_pustym_znacznikiem_przechodzi_migracje(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(polaczenie, katalog=_migracje_przed_0372(tmp_path))
        polaczenie.execute("PRAGMA foreign_keys = OFF")
        _podmiot(polaczenie)
        polaczenie.execute(_WIERSZ_DZIEN_90, ("",))

        db.migruj(polaczenie)

        assert "0372_znacznik_podmiotu_pit36_sprawozdanie" in db.zastosowane_migracje(polaczenie)
        wiersz = polaczenie.execute(
            "SELECT entity_id, etap, podstawa_grosze FROM zly_dlug_cit WHERE id = 1"
        ).fetchone()
        assert wiersz == (_NIP, "dzien_90", 150000)
    finally:
        polaczenie.close()


@pytest.mark.parametrize(
    "etap, podstawa, granica",
    [("dzien_90", 150000, 0), ("rozliczenie", None, None)],
)
def test_insert_bez_entity_id_dostaje_nip(conn: sqlite3.Connection, etap, podstawa, granica):
    _podmiot(conn)
    conn.execute("PRAGMA foreign_keys = OFF")

    conn.execute(
        "INSERT INTO zly_dlug_cit (rozrachunek_id, etap, roznica_id, data_ujecia,"
        " podstawa_grosze, granica_rozliczenia_id)"
        " VALUES (1, ?, 1, '2026-04-01', ?, ?)",
        (etap, podstawa, granica),
    )

    assert conn.execute("SELECT entity_id FROM zly_dlug_cit").fetchone()[0] == _NIP


def _wiersz_bez_znacznika(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(_WIERSZ_DZIEN_90, ("",))


def test_update_samej_kwoty_odrzucany(conn: sqlite3.Connection):
    _wiersz_bez_znacznika(conn)

    with pytest.raises(sqlite3.DatabaseError, match=_KOMUNIKAT):
        conn.execute("UPDATE zly_dlug_cit SET podstawa_grosze = 999 WHERE id = 1")

    assert conn.execute("SELECT podstawa_grosze FROM zly_dlug_cit").fetchone()[0] == 150000


@pytest.mark.parametrize(
    "zmiana",
    [
        "podstawa_grosze = 999",
        "granica_rozliczenia_id = 7",
        "data_ujecia = '2026-04-02'",
        "roznica_id = 2",
        "rozrachunek_id = 2",
    ],
)
def test_update_znacznika_razem_z_kwota_lub_powiazaniem_odrzucany(
    conn: sqlite3.Connection, zmiana: str
):
    _wiersz_bez_znacznika(conn)

    with pytest.raises(sqlite3.DatabaseError, match=_KOMUNIKAT):
        conn.execute(f"UPDATE zly_dlug_cit SET entity_id = ?, {zmiana} WHERE id = 1", (_NIP,))

    assert conn.execute("SELECT entity_id, podstawa_grosze FROM zly_dlug_cit").fetchone() == ("", 150000)


def test_zmiana_juz_ustawionego_znacznika_odrzucana(conn: sqlite3.Connection):
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(_WIERSZ_DZIEN_90, (_NIP,))

    with pytest.raises(sqlite3.DatabaseError, match=_KOMUNIKAT):
        conn.execute("UPDATE zly_dlug_cit SET entity_id = '9999999999' WHERE id = 1")

    assert conn.execute("SELECT entity_id FROM zly_dlug_cit").fetchone()[0] == _NIP
