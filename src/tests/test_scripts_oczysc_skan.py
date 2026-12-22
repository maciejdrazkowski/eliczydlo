"""Testy czyszczenia skanu pisma (`scripts/oczysc_skan.py`) na stronach syntetycznych.

Strona i pole są fikcyjne. Wartości oczekiwane liczę ręcznie w komentarzach przy asercjach.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import numpy as np

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _zaladuj(nazwa: str) -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


oczysc_skan = _zaladuj("oczysc_skan")


def test_duze_szare_pole_zostaje_atramentem_a_napis_w_nim_bialy():
    # Strona 1000 x 1000 px w bieli. Pole 300 x 300 px w szarości 80, w nim biały napis 100 x 60 px
    # (220:280, 200:300). Pole jest większe od jądra zamknięcia (25 px w skali 1/8, czyli 200 px
    # na pełnej stronie), więc bez poprawki tło w polu równa się 80 i pole wybiela się na 255.
    # Z poprawką tło w polu = 0,75 * 255 = 191,25. Norma 80 / 191,25 * 255 = 106,67, potem
    # podział przez punkt bieli 0,92: 106,67 / 255 / 0,92 * 255 = 115,94, obcięte do 115.
    bgr = np.full((1000, 1000, 3), 255, dtype=np.uint8)
    bgr[100:400, 100:400] = 80
    bgr[220:280, 200:300] = 255

    wynik, _ = oczysc_skan.oczysc_strone(bgr, oczysc_skan.Parametry())

    assert int(wynik[150, 150, 0]) == 115
    assert int(wynik[250, 250, 0]) == 255
    assert int(wynik[50, 50, 0]) == 255
