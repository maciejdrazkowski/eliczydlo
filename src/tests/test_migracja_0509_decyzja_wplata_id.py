"""Migracja 0509: `decyzja_organu_wplata.wplata_id` wiąże ratę z wpłatą w rejestrze. Po usunięciu wpłaty wiązanie
się zeruje (`ON DELETE SET NULL`), a rata zostaje w swojej tabeli."""

from __future__ import annotations

import shutil
from pathlib import Path

from eliczydlo.core import db
from tests.conftest import oznacz_podmiot


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def test_migracja_0509_dodaje_wplata_id_bez_zmiany_starych_rat(tmp_path):
    # Rata zapisana przed 0509 dostaje `wplata_id` NULL, bo nie ma wpłaty w rejestrze do wskazania.
    conn = db.polacz(tmp_path / "baza.db")
    db.migruj(conn, katalog=_migracje_do(tmp_path, "0494"))
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, podstawa, data_decyzji, kwota) "
        "VALUES ('vat', '2026-03', 'zaleglosc', 'art. 67a § 1 pkt 1 OP', '2026-05-10', '4000.00')"
    )
    conn.execute(
        "INSERT INTO decyzja_organu_rata (decyzja_id, nr, termin_podany, termin, kwota) "
        "VALUES (1, 1, '2026-06-30', '2026-06-30', '1000.00')"
    )
    conn.execute(
        "INSERT INTO decyzja_organu_wplata (rata_id, data_wplaty, kwota) VALUES (1, '2026-06-29', '1000.00')"
    )
    conn.commit()

    db.migruj(conn)

    kolumny = {r[1] for r in conn.execute("PRAGMA table_info(decyzja_organu_wplata)")}
    assert "wplata_id" in kolumny
    assert conn.execute("SELECT wplata_id FROM decyzja_organu_wplata WHERE id = 1").fetchone()[0] is None


def test_migracja_0509_usuniecie_wplaty_zeruje_wiazanie_i_zostawia_rate(tmp_path):
    # Rata wpisana po 0509 wskazuje wpłatę w rejestrze. Po jej usunięciu `wplata_id` jest NULL, a wiersz raty istnieje.
    conn = db.polacz(tmp_path / "baza.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, podstawa, data_decyzji, kwota) "
        "VALUES ('vat', '2026-03', 'zaleglosc', 'art. 67a § 1 pkt 1 OP', '2026-05-10', '4000.00')"
    )
    conn.execute(
        "INSERT INTO decyzja_organu_rata (decyzja_id, nr, termin_podany, termin, kwota) "
        "VALUES (1, 1, '2026-06-30', '2026-06-30', '1000.00')"
    )
    wplata = conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('vat', '2026-06-29', '2026-03', '1000.00')"
    ).lastrowid
    conn.execute(
        "INSERT INTO decyzja_organu_wplata (rata_id, data_wplaty, kwota, wplata_id) VALUES (1, '2026-06-29', '1000.00', ?)",
        (wplata,),
    )
    conn.commit()

    conn.execute("DELETE FROM wplata WHERE id = ?", (wplata,))
    conn.commit()

    assert conn.execute("SELECT wplata_id FROM decyzja_organu_wplata WHERE id = 1").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM decyzja_organu_wplata").fetchone()[0] == 1
