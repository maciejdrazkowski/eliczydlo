"""Zbuduj nową bazę F02 samym modułem rdzen: reszta niepustych tabel trafia do pominiete.

Zasiew F02 idzie osobnym procesem starego programu (`python -m porownanie zasiew` pod `PY_STARA`, z drzewem
`DRZEWO_STARE`), tak jak w jobie `porownanie`. Ten proces ładuje stary pakiet, a budowa działa w procesie testu
na nowym kodzie, więc stary i nowy kod nigdy nie spotykają się w jednym procesie. Bez `PY_STARA` test się
wywraca z komunikatem, nie jest pomijany. Oczekiwane tabele liczą się z bazy starego programu i z opisu
modułu rdzen, a nie z funkcji budowy.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from eliczydlo.przeniesienie.budowa import zbuduj
from eliczydlo.przeniesienie.opis import wczytaj
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from porownanie import zamkniecie

# Zasiew starym programem biegnie tylko w jobie `porownanie` (`pytest -m stary_program`).
pytestmark = pytest.mark.stary_program

SRC = Path(__file__).resolve().parents[2]
ZEGAR = Zegar(staly=datetime(2026, 12, 31, 12, 0, tzinfo=WARSZAWA))


def _zasiej_starym_programem(tmp_path: Path) -> tuple[Path, Path]:
    interpreter = os.environ.get("PY_STARA")
    drzewo = os.environ.get("DRZEWO_STARE")
    if not interpreter or not drzewo:
        pytest.fail(
            "PY_STARA (interpreter starego programu) i DRZEWO_STARE (src starego programu) muszą być ustawione: "
            "zasiew F02 nie może być pominięty."
        )
    kod = tmp_path / "kod"
    shutil.copytree(SRC / "porownanie", kod / "porownanie", ignore=shutil.ignore_patterns("__pycache__"))
    katalog = tmp_path / "f02"
    wynik = subprocess.run(
        [
            interpreter,
            "-B",
            "-m",
            "porownanie",
            "zasiew",
            "--firma",
            "F02",
            "--katalog",
            str(katalog),
            "--drzewo",
            drzewo,
        ],
        cwd=kod,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert wynik.returncode == 0, f"zasiew F02 starym programem zwrócił {wynik.returncode}:\n{wynik.stdout}{wynik.stderr}"
    return katalog / "config.toml", katalog / "stara.sqlite"


def _niepuste_tabele(baza: Path) -> set[str]:
    # Tabela migracji nie ma losu i nie wchodzi do budowy (`zrodlo._TABELA_MIGRACJI`), więc nie jest tu tabelą z danymi.
    with closing(sqlite3.connect(baza)) as conn:
        nazwy: list[tuple[str]] = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "AND name <> 'schema_migrations'"
        ).fetchall()
        return {
            nazwa
            for (nazwa,) in nazwy
            if conn.execute(f'SELECT 1 FROM "{nazwa}" LIMIT 1').fetchone() is not None
        }


def _tabele_modulu(modul: str) -> set[str]:
    return {tabela.stara for tabela in wczytaj(zamkniecie.OPISY / f"{modul}.toml").tabele}


def _dodaj_dane_poza_rdzeniem(baza: Path) -> None:
    # Zasiew F02 ma dane tylko w rdzeniu. Fikcyjny wiersz w tabeli modułu vat daje tabelę,
    # którą raport musi wymienić przy brakującym module.
    with closing(sqlite3.connect(baza)) as conn:
        conn.execute("INSERT INTO zerowa_sprzedaz_vat (rok) VALUES (2026)")
        conn.commit()


def test_zbuduj_f02_samym_rdzeniem_pomija_reszte_niepustych_tabel(tmp_path: Path) -> None:
    config, stara = _zasiej_starym_programem(tmp_path)
    _dodaj_dane_poza_rdzeniem(stara)
    niepuste = _niepuste_tabele(stara)
    rdzen = _tabele_modulu("rdzen")
    # Bez danych poza rdzeniem sprawdzenie pominiętych tabel byłoby puste i nic by nie dowodziło.
    assert niepuste - rdzen

    raport = zbuduj(stara, config, tmp_path / "nowa.sqlite", ("rdzen",), (), ZEGAR, czesciowo=True)

    # Niepusta tabela rdzenia zostaje przeniesiona, a każda inna niepusta trafia do pominiete.
    assert not set(raport.pominiete) & (niepuste & rdzen)
    assert (niepuste - rdzen) <= set(raport.pominiete)
    # Żaden moduł nie jest jeszcze gotowy (`gotowosc.GOTOWE` jest puste), więc budowa samym rdzeniem nie jest pełna.
    # Moduł tabeli z danymi musi być w brakach.
    assert "vat" in raport.brakujace_moduly
    assert raport.pelny is False
