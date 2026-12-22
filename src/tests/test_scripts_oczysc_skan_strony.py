"""Wielostronicowy TIFF ze skanera: każda klatka to osobna strona (`scripts/oczysc_skan.py`).

Strony są syntetyczne i fikcyjne. Każda ma jednolity kolor, więc wartość piksela [0, 0] pokazuje,
która strona została wczytana i w jakiej kolejności.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from PIL import Image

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


def test_wielostronicowy_tif_daje_wszystkie_strony_w_kolejnosci(tmp_path: Path):
    # Pięć stron: jasność 10, 60, 110, 160, 210 (kolor każdej strony jest jednolity). Bez poprawki
    # `cv2.imdecode` zwraca tylko pierwszą klatkę, czyli jedną stronę o jasności 10.
    jasnosci = [10, 60, 110, 160, 210]
    klatki = [Image.new("RGB", (40, 30), (j, j, j)) for j in jasnosci[1:]]
    tif = tmp_path / "pismo.tif"
    Image.new("RGB", (40, 30), (jasnosci[0],) * 3).save(tif, save_all=True, append_images=klatki)

    strony = oczysc_skan.wczytaj_strony_bgr(tif)

    assert len(strony) == 5
    assert [int(s[0, 0, 0]) for s in strony] == jasnosci
    assert all(s.shape == (30, 40, 3) for s in strony)


def test_pojedynczy_obraz_daje_jedna_strone(tmp_path: Path):
    # Zwykły PNG: jedna klatka, jasność 200, bez zmian kolorów.
    png = tmp_path / "strona.png"
    Image.new("RGB", (20, 10), (200, 200, 200)).save(png)

    strony = oczysc_skan.wczytaj_strony_bgr(png)

    assert len(strony) == 1
    assert int(strony[0][0, 0, 0]) == 200


def test_o_liczbie_stron_decyduje_format_a_nie_rozszerzenie(tmp_path: Path):
    # Animowany GIF z dwiema klatkami (10 i 60) zapisany jako `.jpg`. Format to GIF, nie TIFF,
    # więc jest jedna strona, jak MPO z telefonu, gdzie druga klatka to podgląd tego samego ujęcia.
    # Test nie wymaga pliku MPO: sprawdza regułę formatu, a GIF z dwiema klatkami wchodzi tą samą drogą co MPO.
    klatki = [Image.new("RGB", (40, 30), (10, 10, 10)), Image.new("RGB", (40, 30), (60, 60, 60))]
    jpg = tmp_path / "zdjecie.jpg"
    klatki[0].save(jpg, format="GIF", save_all=True, append_images=klatki[1:])
    with Image.open(jpg) as obraz:
        assert obraz.n_frames == 2

    strony = oczysc_skan.wczytaj_strony_bgr(jpg)

    assert len(strony) == 1
    assert strony[0].shape == (30, 40, 3)
