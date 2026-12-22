"""Testy kroku mypy bramki statycznej (`scripts/bramka.py`).

Krok ocenia wynik mypy po liniach `: error:` i po kodzie wyjścia. Brak mypy w venv
(`No module named mypy`, kod 1) albo awaria mypy (traceback, kod 2) bez linii błędów
nie może wyjść jako „OK”: wtedy typów nikt nie sprawdził (uwaga C271#6).

Liczby policzone ręcznie: `DLUG_BAZOWY = 0`, zero linii błędów poza `LANE_STRICT`
w każdym przypadku poniżej, więc o wyniku decyduje wyłącznie kod wyjścia i obecność linii.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _zaladuj_bramke() -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    nazwa = "_bramka_skrypt"
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / "bramka.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


bramka = _zaladuj_bramke()


def _mypy_zwraca(monkeypatch, *, kod: int, wyjscie: str = "", blad: str = "") -> None:
    """Podmienia uruchomienie mypy: zwraca zadany kod wyjścia i treść, bez wołania prawdziwego mypy."""

    def atrapa(polecenie, **_):
        return subprocess.CompletedProcess(polecenie, kod, stdout=wyjscie, stderr=blad)

    monkeypatch.setattr(bramka.subprocess, "run", atrapa)


def test_brak_mypy_w_venv_nie_przepuszcza_zmiany(monkeypatch, capsys):
    """`python -m mypy` bez modułu kończy się kodem 1 i bez linii `: error:`: zero błędów to nie wynik."""
    _mypy_zwraca(monkeypatch, kod=1, blad="/usr/bin/python3: No module named mypy\n")

    kod, opis = bramka._uruchom_mypy(rygor=False)

    assert kod == 1
    assert opis.startswith("BŁĄD") and "kod 1" in opis


def test_awaria_mypy_z_tracebackiem_nie_przepuszcza_zmiany(monkeypatch, capsys):
    """Kod 2 to awaria samego mypy (traceback), nie lista błędów kodu: zmiany nie wolno przepuścić."""
    _mypy_zwraca(monkeypatch, kod=2, blad="Traceback (most recent call last):\nRuntimeError: uszkodzony cache\n")

    kod, opis = bramka._uruchom_mypy(rygor=False)

    assert kod == 1
    assert opis.startswith("BŁĄD") and "kod 2" in opis


def test_czysty_mypy_przepuszcza_zmiane(monkeypatch, capsys):
    """Kod 0 i komunikat sukcesu: krok przechodzi, dług zostaje 0 (granica przeciwna do blokady)."""
    _mypy_zwraca(monkeypatch, kod=0, wyjscie="Success: no issues found in 158 source files\n")

    kod, opis = bramka._uruchom_mypy(rygor=False)

    assert kod == 0
    assert opis.startswith("OK")
