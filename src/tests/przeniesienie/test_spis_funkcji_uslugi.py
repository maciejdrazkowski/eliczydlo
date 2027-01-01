"""Spis funkcji: wiersze `usluga:` biorą tylko usługi, które okno albo strona faktycznie użyły.

Tabele są fikcyjne i leżą w katalogu tymczasowym. `scripts/` nie jest pakietem, więc skrypt ładujemy po ścieżce.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

SKRYPT = Path(__file__).resolve().parents[2] / "scripts" / "spis_funkcji.py"


def _zaladuj_skrypt() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("spis_funkcji_uslugi", SKRYPT)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    # Dataclass z `slots` szuka swojego modułu w `sys.modules`, więc moduł musi tam być przed wykonaniem.
    sys.modules[specyfikacja.name] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


spis = _zaladuj_skrypt()


def test_usluga_uzyta_w_oknie_lub_na_stronie_wchodzi_a_nieuzywana_nie(tmp_path: Path) -> None:
    adaptery = tmp_path / "adaptery.tsv"
    adaptery.write_text("adapter\tokno\tstrona\n", encoding="utf-8")
    trasy = tmp_path / "trasy.tsv"
    trasy.write_text("plik\tfunkcja\n", encoding="utf-8")
    uslugi = tmp_path / "uslugi-wejscia.tsv"
    uslugi.write_text(
        "modul\tfunkcja\tokno\tstrona\n"
        "fikcyjna\tu_okno\t1\t0\n"
        "fikcyjna\tu_strona\t0\t1\n"
        "fikcyjna\tu_nic\t0\t0\n",
        encoding="utf-8",
    )
    uslugi_spisu = {w.stare: w for w in spis.wiersze(adaptery, trasy, uslugi) if w.stare.startswith("usluga:")}
    assert set(uslugi_spisu) == {"usluga:fikcyjna.u_okno", "usluga:fikcyjna.u_strona"}
    okno = uslugi_spisu["usluga:fikcyjna.u_okno"]
    strona = uslugi_spisu["usluga:fikcyjna.u_strona"]
    assert (okno.okno, okno.strona) == (1, 0)
    assert (strona.okno, strona.strona) == (0, 1)
