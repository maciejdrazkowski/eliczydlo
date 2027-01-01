"""Kopia bazy firmy przy zajętej bazie i przy braku miejsca: odmowa `rdzen.kopia_nieudana`, bez oddanego pliku.

Zajęcie bazy robi osobny proces z `tests.atrapy.zajecie_bazy`. Kontekst to tylko połączenie, bo `kopia` czyta z niego bazę.
"""

from __future__ import annotations

import errno
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.rdzen import usluga
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.zajecie_bazy import wylaczna


@pytest.fixture
def baza(tmp_path: Path) -> Path:
    plik = tmp_path / "eliczydlo.db"
    conn = sqlite3.connect(plik)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.execute("INSERT INTO t (x) VALUES (1)")
        conn.commit()
    finally:
        conn.close()
    return plik


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    return cast(Kontekst, SimpleNamespace(conn=conn))


def test_kopia_przy_zajetej_bazie_odmawia_w_limicie(baza: Path) -> None:
    conn = otworz(baza)
    try:
        with wylaczna(baza), pytest.raises(Odmowa) as blad:
            usluga.kopia(_kontekst(conn), usluga.Kopia())

        assert blad.value.kod == "rdzen.kopia_nieudana"
        assert "zajęta" in blad.value.komunikat
        assert not conn.in_transaction
    finally:
        conn.close()


def test_kopia_przy_braku_miejsca_odmawia_z_jego_przyczyna(baza: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def bez_miejsca(*_: object, **__: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(usluga, "skopiuj_baze", bez_miejsca)
    conn = otworz(baza)
    try:
        with pytest.raises(Odmowa) as blad:
            usluga.kopia(_kontekst(conn), usluga.Kopia())
    finally:
        conn.close()

    assert blad.value.kod == "rdzen.kopia_nieudana"
    assert "na dysku zabrakło miejsca" in blad.value.komunikat
