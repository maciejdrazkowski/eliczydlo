"""Entrypoint: `python -m eliczydlo.gui` (docelowo `pythonw.exe -m
eliczydlo.gui` bez okna konsoli,). Nic poza wywołaniem
`aplikacja.uruchom` — cała logika startu (wątek
bazy, ekran awaryjny) mieszka w `gui/aplikacja.py`, żeby dało się ją
przetestować bez uruchamiania modułu jako skryptu."""

from __future__ import annotations

import sys
from pathlib import Path

# src/ na sys.path — ten sam wzorzec co eliczydlo/__main__.py (CLI),
# żeby `python -m eliczydlo.gui` działało bez instalacji edytowalnej.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# Log i `excepthook` przed importem aplikacji: jej moduły ciągną domenę i Qt, więc ich awaria
# musi zostawić ślad w gui.log.
from eliczydlo.gui import logowanie  # noqa: E402 — po sys.path.insert celowo

logowanie.zainstaluj_wczesnie()

from eliczydlo.gui.aplikacja import uruchom  # noqa: E402 — po logu i hooku celowo

if __name__ == "__main__":
    sys.exit(uruchom())
