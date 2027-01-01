"""Zbuduj nową bazę F02 samym modułem rdzen: reszta niepustych tabel trafia do pominiete.

Zasiew F02 robi `porownanie.zasiew.zasiej`, więc test wymaga drzewa starego programu na ścieżce
importu, tak jak test zasiewu. Oczekiwane tabele liczą się z bazy starego programu i z opisu
modułu rdzen, a nie z funkcji budowy.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from eliczydlo.przeniesienie.budowa import zbuduj
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from porownanie import zamkniecie
from porownanie.zasiew import zasiej

ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=WARSZAWA))


def _niepuste_tabele(baza: Path) -> set[str]:
    with closing(sqlite3.connect(baza)) as conn:
        nazwy: list[tuple[str]] = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {
            nazwa
            for (nazwa,) in nazwy
            if conn.execute(f'SELECT 1 FROM "{nazwa}" LIMIT 1').fetchone() is not None
        }


def _tabele_modulu(modul: str) -> set[str]:
    return {tabela.stara for tabela in wczytaj(zamkniecie.OPISY / f"{modul}.toml").tabele}


def test_zbuduj_f02_samym_rdzeniem_pomija_reszte_niepustych_tabel(tmp_path: Path) -> None:
    config, stara = zasiej("F02", tmp_path)
    niepuste = _niepuste_tabele(stara)
    rdzen = _tabele_modulu("rdzen")

    raport = zbuduj(stara, config, tmp_path / "nowa.sqlite", ("rdzen",), (), ZEGAR, czesciowo=True)

    # Niepusta tabela rdzenia zostaje przeniesiona, a każda inna niepusta trafia do pominiete.
    assert not set(raport.pominiete) & (niepuste & rdzen)
    assert (niepuste - rdzen) <= set(raport.pominiete)
    # Gdy F02 ma dane poza rdzeniem, budowa jest częściowa i nie jest pełna.
    assert raport.pelny is (not niepuste - rdzen)
