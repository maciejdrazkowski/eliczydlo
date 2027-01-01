"""Polecenie `los_testow.py modul` i stan początkowy `LOS.tsv` (kontrakt FE, krok FE-4).

Czerwone kontrole `sprawdz` są w `src/tests/test_scripts_los_testow.py`. Tu jest wypisywanie wierszy modułu
i to, że spis początkowy daje same wiersze `DO_DECYZJI` i `CZEKA`.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _zaladuj(nazwa: str) -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location(nazwa, SCIEZKA_SCRIPTS / f"{nazwa}.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules[nazwa] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


los_testow = _zaladuj("los_testow")

NAGLOWEK = "plik\ttesty\ttestow\tlos\tmodul\tnastepca\tpowod\tczytal\tpotwierdzil\tstan\tcommit\n"


def test_los_poczatkowy_z_prawdziwego_spisu_ma_same_do_decyzji_i_czeka() -> None:
    spis = los_testow.wczytaj_spis((los_testow.KORZEN / los_testow.SPIS_POCZATKOWY).read_text(encoding="utf-8"))
    wiersze = los_testow.los_poczatkowy(spis)
    assert len(wiersze) == len(spis) == 1029
    assert all(w.los == "DO_DECYZJI" and w.stan == "CZEKA" and w.testy == "*" for w in wiersze)


def test_modul_wypisuje_tylko_wiersze_podanego_modulu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    katalog = tmp_path / "src" / "tests"
    katalog.mkdir(parents=True)
    (katalog / "LOS.tsv").write_text(
        NAGLOWEK
        + "src/tests/przyklady/a.py\t*\t2\tDO_DECYZJI\tpit\t\t\t\t\tCZEKA\t\n"
        + "src/tests/przyklady/b.py\t*\t1\tDO_DECYZJI\tvat\t\t\t\t\tCZEKA\t\n"
        + "src/tests/przyklady/c.py\t*\t3\tPRZYKLAD\tpit\t\t\tS1\tS2\tZASTAPIONY\t\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(los_testow, "KORZEN", tmp_path)

    assert los_testow.main(["modul", "pit"]) == 0

    assert capsys.readouterr().out == (
        NAGLOWEK
        + "src/tests/przyklady/a.py\t*\t2\tDO_DECYZJI\tpit\t\t\t\t\tCZEKA\t\n"
        + "src/tests/przyklady/c.py\t*\t3\tPRZYKLAD\tpit\t\t\tS1\tS2\tZASTAPIONY\t\n"
    )
