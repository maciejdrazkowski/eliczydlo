"""Odczyt `jest_wystawiona`: faktura wystawiona, szkic, odrzucona próba i numer, którego nie ma.

Wartości są zapisane ręcznie z opisu: szkic nie ma zatwierdzenia, a numer 999 nie istnieje w tej bazie.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_odczyt
from eliczydlo.silnik.kontekst import Kontekst
from tests.atrapy.faktury_sprzedazy import odrzuc_ostatnia_probe, szkic_sprzedazy, zatwierdz_sprzedaz
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "faktury.sqlite")
    try:
        yield kontekst_testowy(conn)
    finally:
        conn.close()


def test_faktura_wystawiona_jest_wystawiona(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)
    zatwierdz_sprzedaz(k.conn, faktura_id)

    assert usluga_odczyt.jest_wystawiona(k, faktura_id) is True


def test_szkic_nie_jest_wystawiony(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)

    assert usluga_odczyt.jest_wystawiona(k, faktura_id) is False


def test_numer_ktorego_nie_ma_nie_jest_wystawiony(k: Kontekst) -> None:
    szkic_sprzedazy(k.conn)

    assert usluga_odczyt.jest_wystawiona(k, 999) is False


def test_faktura_z_odrzucona_ostatnia_proba_nie_jest_wystawiona(k: Kontekst) -> None:
    faktura_id = szkic_sprzedazy(k.conn)
    zatwierdz_sprzedaz(k.conn, faktura_id)
    odrzuc_ostatnia_probe(k.conn, faktura_id)

    assert usluga_odczyt.jest_wystawiona(k, faktura_id) is False
