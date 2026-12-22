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
    # Strona 1600 x 1600 px w bieli. Pole 1200 x 1200 px (200:1400) w szarości 80, w nim biały napis
    # 200 x 80 px (700:900 w poziomie, 760:840 w pionie). Pole ma 150 px w skali 1/8, więc jest większe
    # od jądra zamknięcia (25 px). Bez poprawki tło w polu równa się 80 i pole wybiela się na 255.
    # Próbka (400, 400) leży 200 px od krawędzi pola, czyli 25 px w skali 1/8. Zamknięcie i rozmycie
    # (sigma 6 px) dają tam dokładnie 80.
    # Papier: 95. percentyl kanału w skali 1/8 to 255, bo poniżej 255 leży 56 % pikseli (pole).
    # Podłoga tła: 0,75 * 255 = 191,25 > 80, więc tło w próbce = 191,25.
    # Norma: 80 / 191,25 * 255 = 106,67. Punkt bieli 0,92: 106,67 / 0,92 = 115,94, obcięte do 115.
    bgr = np.full((1600, 1600, 3), 255, dtype=np.uint8)
    bgr[200:1400, 200:1400] = 80
    bgr[760:840, 700:900] = 255

    wynik, _ = oczysc_skan.oczysc_strone(bgr, oczysc_skan.Parametry())

    assert int(wynik[400, 400, 0]) == 115
    # Napis: biel 255 daje normę co najmniej 255 (po przycięciu 255), poza maską atramentu, więc zostaje biały.
    assert int(wynik[800, 800, 0]) == 255
    # Papier poza polem: tło 255, poza maską.
    assert int(wynik[50, 50, 0]) == 255
