"""Kopia bazy nie zaczyna się w cudzej transakcji: wycofanie by ją po cichu zgubiło."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.silnik.baza.kopiowanie import skopiuj_baze


def test_kopia_w_otwartej_transakcji_to_blad_programu_i_nie_cofa_zmian(tmp_path: Path) -> None:
    zrodlo = sqlite3.connect(tmp_path / "zrodlo.db", isolation_level=None)
    zrodlo.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, wartosc TEXT NOT NULL) STRICT")
    zrodlo.execute("BEGIN")
    zrodlo.execute("INSERT INTO t (wartosc) VALUES ('w-transakcji')")
    cel = tmp_path / "kopia.db"

    with pytest.raises(ValueError, match="otwartej transakcji"):
        skopiuj_baze(zrodlo, cel)

    # Transakcja dalej trwa i widać w niej zapis, bo kopia nie wykonała ROLLBACK.
    assert zrodlo.in_transaction
    assert zrodlo.execute("SELECT wartosc FROM t").fetchall() == [("w-transakcji",)]
    assert not cel.exists()
    zrodlo.execute("ROLLBACK")
    zrodlo.close()
