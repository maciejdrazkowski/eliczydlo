"""Plik `stary_schemat.tsv` jest zgodny ze świeżą bazą starego programu."""

import importlib.util
from pathlib import Path
from types import ModuleType

from eliczydlo.przeniesienie.zrodlo import STARY_SCHEMAT

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _zaladuj_skrypt() -> ModuleType:
    """`scripts/` nie jest pakietem, więc skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(
        "stary_schemat_skrypt", SCIEZKA_SCRIPTS / "stary_schemat.py"
    )
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    return modul


def test_stary_schemat_tsv_jest_aktualny() -> None:
    skrypt = _zaladuj_skrypt()

    tekst = skrypt.tekst_wzorca(skrypt.swiezy_schemat())

    assert STARY_SCHEMAT.read_text(encoding="utf-8") == tekst
