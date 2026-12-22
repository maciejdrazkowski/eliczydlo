"""Testy skryptu `scripts/oznacz_testy_gui.py` na danych fikcyjnych w katalogu tymczasowym.

Job `testy` sprawdza oznaczenie przez `--sprawdz`. Skrypt musi więc odróżniać marker, który realnie
obowiązuje (ostatnie modułowe `pytestmark`), od napisu w docstringu albo od markera nadpisanego niżej.
Kody wyjścia liczone ręcznie z przepisu w `main`: 0 gdy wszystkie pliki GUI są oznaczone i nie ma konfliktu,
1 gdy któryś brakuje albo ma konflikt.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _zaladuj(nazwa: str) -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


oznacz_testy_gui = _zaladuj("oznacz_testy_gui")

_GUI_Z_MARKEREM = '''"""Test okna."""

import pytest

pytestmark = pytest.mark.gui


def test_okno(qtbot):
    assert qtbot is not None
'''

# Marker gui jest, ale niżej inny `pytestmark` go nadpisuje: pytest widzi tylko skipif.
_GUI_NADPISANY = '''"""Test okna."""

import pytest

pytestmark = pytest.mark.gui
pytestmark = pytest.mark.skipif(True, reason="nadpisuje marker")


def test_okno(qtbot):
    assert qtbot is not None
'''

# Napis markera tylko w docstringu: nie ma przypisania `pytestmark`, więc plik nie jest oznaczony.
_GUI_TYLKO_W_DOCSTRINGU = '''"""Dokumentacja: pytestmark = pytest.mark.gui."""

import pytest


def test_okno(qtbot):
    assert qtbot is not None
'''


def _katalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tresc: str) -> Path:
    plik = tmp_path / "test_okno.py"
    plik.write_text(tresc, encoding="utf-8")
    monkeypatch.setattr(oznacz_testy_gui, "KATALOG_TESTOW", tmp_path)
    return plik


def test_plik_z_markerem_gui_na_koncu_przechodzi_sprawdzenie(tmp_path, monkeypatch):
    _katalog(tmp_path, monkeypatch, _GUI_Z_MARKEREM)
    assert oznacz_testy_gui.main(["--sprawdz"]) == 0


def test_marker_nadpisany_pozniejszym_pytestmark_to_konflikt(tmp_path, monkeypatch, capsys):
    _katalog(tmp_path, monkeypatch, _GUI_NADPISANY)
    assert oznacz_testy_gui.main(["--sprawdz"]) == 1
    assert "KONFLIKT pytestmark bez markera gui" in capsys.readouterr().out


def test_konflikt_nie_jest_zapisywany_przez_oznaczanie(tmp_path, monkeypatch):
    plik = _katalog(tmp_path, monkeypatch, _GUI_NADPISANY)
    assert oznacz_testy_gui.main([]) == 1
    assert plik.read_text(encoding="utf-8") == _GUI_NADPISANY


def test_marker_w_docstringu_nie_oznacza_pliku(tmp_path, monkeypatch, capsys):
    _katalog(tmp_path, monkeypatch, _GUI_TYLKO_W_DOCSTRINGU)
    assert oznacz_testy_gui.main(["--sprawdz"]) == 1
    assert "BRAK markera gui: test_okno.py" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("tresc", "oczekiwane"),
    [(_GUI_Z_MARKEREM, True), (_GUI_NADPISANY, False), (_GUI_TYLKO_W_DOCSTRINGU, False)],
)
def test_ma_znacznik_gui_czyta_ostatnie_przypisanie(tresc, oczekiwane):
    drzewo = ast.parse(tresc)
    assert oznacz_testy_gui.ma_znacznik_gui(drzewo) is oczekiwane
