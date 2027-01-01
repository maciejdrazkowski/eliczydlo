"""Zapis `dalej.json` przez stronę przed kodem 22 (pole `config` albo `nowe_ksiegi`, nigdy oba).

Plik ma dokładnie jeden klucz: `config` albo `nowe_ksiegi`. Czyta go okno w `okno/wybor.py`.
Dane są fikcyjne, a katalog stanu leży w katalogu tymczasowym.
"""

from __future__ import annotations

import json
from pathlib import Path

from eliczydlo.strona.start import NAZWA_DALEJ, zapisz_dalej


def test_bez_configu_zapisuje_nowe_ksiegi(tmp_path: Path) -> None:
    zapisz_dalej(tmp_path / "stan", None)
    dane = json.loads((tmp_path / "stan" / NAZWA_DALEJ).read_text(encoding="utf-8"))
    assert dane == {"nowe_ksiegi": True}


def test_z_configiem_zapisuje_tylko_config(tmp_path: Path) -> None:
    config = tmp_path / "firma" / "config.toml"
    zapisz_dalej(tmp_path, config)
    dane = json.loads((tmp_path / NAZWA_DALEJ).read_text(encoding="utf-8"))
    assert dane == {"config": str(config)}


def test_ponowny_zapis_nadpisuje_poprzedni_klucz(tmp_path: Path) -> None:
    # Poprzedni `config` nie może zostać obok `nowe_ksiegi`, bo plik ma mieć dokładnie jeden klucz.
    zapisz_dalej(tmp_path, tmp_path / "config.toml")
    zapisz_dalej(tmp_path, None)
    dane = json.loads((tmp_path / NAZWA_DALEJ).read_text(encoding="utf-8"))
    assert dane == {"nowe_ksiegi": True}
