"""Tryb nowego pliku bazy wynika z umaski procesu.

SQLite zakłada plik bazy z trybem 0644, więc przy `UMask=0007` unitów
serwera baza wychodziła 0640: proces strony (`eliczydlo-web`, dostęp do
danych przez grupę `eliczydlo`) nie mógł do niej pisać. `db.polacz`
zakłada brakujący plik sam, z trybem 0666 minus umaska.

MUTACJA-DOWOD: usuń wywołanie `_utworz_plik_wedlug_umaski(sciezka_bazy)`
z `db.polacz` — `test_nowa_baza_ma_tryb_z_umaski` czerwienieje (0o640
zamiast 0o660). Sprawdzone w WSL Ubuntu-24.04.
"""

from __future__ import annotations

import os
import stat
import sys

import pytest

from eliczydlo.core import db

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="tryb pliku POSIX i umaska nie istnieją na Windows (serwer to Linux)",
)


@pytest.fixture
def umaska_serwera():
    poprzednia = os.umask(0o007)
    try:
        yield
    finally:
        os.umask(poprzednia)


def test_nowa_baza_ma_tryb_z_umaski(tmp_path, umaska_serwera):
    sciezka = tmp_path / "dane" / "eliczydlo.db"
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
    finally:
        conn.close()
    assert stat.S_IMODE(sciezka.stat().st_mode) == 0o660


def test_istniejacej_bazy_nie_zmienia(tmp_path, umaska_serwera):
    sciezka = tmp_path / "eliczydlo.db"
    db.polacz(sciezka).close()
    os.chmod(sciezka, 0o600)
    db.polacz(sciezka).close()
    assert stat.S_IMODE(sciezka.stat().st_mode) == 0o600
