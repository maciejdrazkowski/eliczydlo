"""Polecenie `los_testow.py usun --modul M`: odmowa albo lista plików, bez kasowania.

Testy leżą w nowym zakresie, bo plik starego zakresu z nowym testem zmieniłby
liczbę testów w `LOS.tsv` i wymagał zmiany losu cudzego pliku.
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


def _wiersz(
    plik: str,
    modul: str = "pit",
    los: str = "MODUL",
    nastepca: str = "",
    stan: str = "ZASTAPIONY",
    testow: int = 1,
) -> los_testow.Wiersz:
    return los_testow.Wiersz(plik, "*", testow, los, modul, nastepca, "", "S1", "S2", stan, "")


def test_modul_bez_wierszy_jest_odmowa() -> None:
    wiersze = (_wiersz("src/tests/a.py", modul="vat"),)
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == ("moduł pit nie ma wierszy w LOS.tsv",)


def test_wiersz_do_decyzji_blokuje_usuniecie() -> None:
    wiersze = (_wiersz("src/tests/a.py", los="DO_DECYZJI", stan="CZEKA"),)
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == (
        "src/tests/a.py: los DO_DECYZJI",
        "src/tests/a.py: stan CZEKA",
    )


def test_stan_czeka_blokuje_usuniecie() -> None:
    wiersze = (_wiersz("src/tests/a.py", los="MODUL", stan="CZEKA"),)
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == ("src/tests/a.py: stan CZEKA",)


def test_nastepca_bez_stanu_zastapiony_blokuje_usuniecie() -> None:
    wiersze = (_wiersz("src/tests/a.py", los="PRZYKLAD", nastepca="src/tests/przyklady/test_nowy.py", stan="CZEKA"),)
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == (
        "src/tests/a.py: stan CZEKA",
        "src/tests/a.py: następca src/tests/przyklady/test_nowy.py bez stanu ZASTAPIONY",
    )


def test_nastepca_zastapiony_nie_blokuje_usuniecia() -> None:
    wiersze = (_wiersz("src/tests/a.py", los="PRZYKLAD", nastepca="src/tests/przyklady/test_nowy.py"),)
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == ()


def test_plik_z_wierszem_innego_modulu_blokuje_usuniecie() -> None:
    wiersze = (_wiersz("src/tests/a.py", modul="pit"), _wiersz("src/tests/a.py", modul="vat"))
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == (
        "src/tests/a.py: plik ma wiersze innego modułu albo losu ZOSTAJE",
    )


def test_plik_z_losem_zostaje_blokuje_usuniecie() -> None:
    wiersze = (_wiersz("src/tests/b.py", modul="pit", los="ZOSTAJE"),)
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == (
        "src/tests/b.py: plik ma wiersze innego modułu albo losu ZOSTAJE",
    )


def test_usuniety_wiersz_nie_blokuje_i_nie_trafia_na_liste() -> None:
    wiersze = (_wiersz("src/tests/a.py", stan="USUNIETY"), _wiersz("src/tests/b.py"))
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == ()
    assert los_testow.pliki_do_usuniecia(wiersze, "pit") == ("src/tests/b.py",)


def test_pliki_do_usuniecia_sa_posortowane_i_bez_powtorzen() -> None:
    wiersze = (
        _wiersz("src/tests/b.py"),
        _wiersz("src/tests/a.py"),
        _wiersz("src/tests/b.py", los="PRZYKLAD"),
        _wiersz("src/tests/c.py", modul="vat"),
    )
    assert los_testow.powody_odmowy_usuniecia(wiersze, "pit") == ()
    assert los_testow.pliki_do_usuniecia(wiersze, "pit") == ("src/tests/a.py", "src/tests/b.py")


@pytest.fixture
def drzewo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Drzewo z plikami testów, a skrypt wskazuje na nie zamiast repozytorium."""
    katalog = tmp_path / "src" / "tests"
    katalog.mkdir(parents=True)
    for nazwa in ("a.py", "b.py"):
        (katalog / nazwa).write_text("def test_x():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(los_testow, "KORZEN", tmp_path)
    return tmp_path


def _zapisz_los(korzen: Path, wiersze: list[los_testow.Wiersz]) -> None:
    (korzen / los_testow.LOS).write_text(los_testow.tekst_losu(wiersze), encoding="utf-8")


def test_usun_z_odmowa_zwraca_1_i_pisze_powody_na_stderr(drzewo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _zapisz_los(drzewo, [_wiersz("src/tests/a.py", los="DO_DECYZJI", stan="CZEKA")])
    assert los_testow.main(["usun", "--modul", "pit"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "src/tests/a.py: los DO_DECYZJI\nsrc/tests/a.py: stan CZEKA\n"


def test_usun_bez_odmowy_wypisuje_pliki_i_niczego_nie_kasuje(drzewo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _zapisz_los(drzewo, [_wiersz("src/tests/b.py"), _wiersz("src/tests/a.py")])
    assert los_testow.main(["usun", "--modul", "pit"]) == 0
    assert capsys.readouterr().out == "src/tests/a.py\nsrc/tests/b.py\n"
    assert (drzewo / "src" / "tests" / "a.py").is_file()
    assert (drzewo / "src" / "tests" / "b.py").is_file()
