"""Migracja 0051: `rejestr_vat_zakup.data_wplywu` z chwili KSeF na dzień w Polsce.

Wcześniej rejestr przepisywał do `data_wplywu` chwilę z KSeF z godziną i
strefą, a JPK_V7M (typ `TDataT`) odmawiał takiego pliku. Test podnosi bazę na
0050 z wierszami w starym kształcie i sprawdza, że po migracji zostaje sam
dzień w Polsce, a `okres` i wiersze bez strefy zostają nietknięte."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu


def _katalog_do(numer: str, tmp_path):
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= numer:  # migracje do `numer` WŁĄCZNIE
            shutil.copy(plik, katalog / plik.name)
    return katalog


@pytest.fixture
def stara(tmp_path):
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=_katalog_do("0050", tmp_path))
    yield conn
    conn.close()


def _wiersz_sprzed_0051(conn: sqlite3.Connection, nr: int, data_wplywu: str) -> int:
    """Wiersz rejestru tak, jak zapisywał go program przed 0051."""
    nr_ksef = f"1122003098-20261104-37F736C000BA-{nr:02d}"
    faktura_id = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, data="2026-11-04")
    # Wiersz zapisany wprost: `zasilanie_zakup` czyta kolumny z 0121, a ta baza stoi na 0050.
    cur = conn.execute(
        """
        INSERT INTO rejestr_vat_zakup (
            okres, faktura_zakupu_id, nazwa_dostawcy, dowod_zakupu, data_zakupu,
            data_wplywu, nr_ksef, prawo_do_odliczenia, k_42, k_43
        ) VALUES ('2026-11', ?, 'Dostawca Sp. z o.o.', 'F/1', '2026-11-04', ?, ?, 'pelne', '1000.00', '230.00')
        """,
        (faktura_id, data_wplywu, nr_ksef),
    )
    rv_id = cur.lastrowid
    conn.commit()
    return rv_id


@pytest.mark.parametrize(
    ("przed", "po"),
    [
        # Typowy znacznik czasu UTC z KSeF.
        ("2026-11-04T06:57:34.088427+00:00", "2026-11-04"),
        # Zima UTC+1 i lato UTC+2 na przełomie dnia.
        ("2026-11-30T23:00:00+00:00", "2026-12-01"),
        ("2026-11-30T22:59:59+00:00", "2026-11-30"),
        ("2026-08-31T22:00:00+00:00", "2026-09-01"),
        ("2026-08-31T21:59:59Z", "2026-08-31"),
        # 2026: czas letni od 29.03 01:00 UTC do 25.10 01:00 UTC.
        ("2026-03-28T22:30:00+00:00", "2026-03-28"),
        ("2026-03-29T22:30:00+00:00", "2026-03-30"),
        ("2026-10-24T22:30:00+00:00", "2026-10-25"),
        ("2026-10-25T22:30:00+00:00", "2026-10-25"),
        # Chwila w innej strefie liczy się przez UTC.
        ("2026-11-30T19:30:00-04:00", "2026-12-01"),
        # Sam dzień i chwila bez strefy zostają bez zmian (bez zgadywania).
        ("2026-11-04", "2026-11-04"),
        ("2026-11-30T23:30:00", "2026-11-30T23:30:00"),
    ],
)
def test_migracja_0051_zamienia_chwile_na_dzien_w_polsce(stara, przed, po):
    rv_id = _wiersz_sprzed_0051(stara, 1, przed)

    db.migruj(stara)

    wiersz = stara.execute(
        "SELECT data_wplywu, okres FROM rejestr_vat_zakup WHERE id = ?", (rv_id,)
    ).fetchone()
    assert wiersz[0] == po
    assert wiersz[1] == "2026-11"
