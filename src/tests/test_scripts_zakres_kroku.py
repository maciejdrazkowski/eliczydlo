"""Zakres grupowego biegu: `scripts/zakres_kroku.py`.

Drzewo modułów jest katalogiem tymczasowym z fikcyjnymi regułami i importami.
Ścieżki zmian mają postać, jaką zwraca `git diff --relative` względem `src/`.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.uklad import NOWE_KATALOGI, NOWE_PLIKI

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _zaladuj() -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location("zakres_kroku", SCIEZKA_SCRIPTS / "zakres_kroku.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules["zakres_kroku"] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


def _regula(pakiet: Path, modul: str, tresc: str) -> None:
    katalog = pakiet / "moduly" / modul
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "reguly.py").write_text(tresc, encoding="utf-8")


@pytest.fixture
def zk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """Cztery moduły z reguły i łańcuchem importów: ksiegi -> pit -> rdzen, zus -> ksiegi.

    Katalog `szkic` nie ma reguł, więc do biegu nie wchodzi.
    """
    modul = _zaladuj()
    pakiet = tmp_path / "eliczydlo"
    _regula(pakiet, "rdzen", "WYBORY = ()\n")
    _regula(pakiet, "pit", "from eliczydlo.moduly.rdzen import dane\n")
    _regula(pakiet, "ksiegi", "from eliczydlo.moduly.pit import usluga\n")
    _regula(pakiet, "zus", "from moduly import ksiegi\n")
    (pakiet / "moduly" / "szkic").mkdir(parents=True)
    (pakiet / "moduly" / "szkic" / "dane.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setattr(modul, "PAKIET", pakiet)
    return modul


def test_zmiana_przykladu_daje_modul_i_moduly_zalezne_posrednio(zk: ModuleType) -> None:
    wynik = zk.zakres(("przyklady/pit/prog_zaliczki/001.toml",))
    assert wynik == zk.Zakres(moduly=("ksiegi", "pit", "zus"), stary_kod=False)


def test_zmiana_silnika_i_sciezki_nieznanej_daje_wszystkie_moduly(zk: ModuleType) -> None:
    wszystkie = ("ksiegi", "pit", "rdzen", "zus")
    assert zk.zakres(("silnik/kwoty.py",)) == zk.Zakres(moduly=wszystkie, stary_kod=False)
    assert zk.zakres(("pyproject.toml",)) == zk.Zakres(moduly=wszystkie, stary_kod=False)
    assert zk.zakres(("przyklady/format.py",)) == zk.Zakres(moduly=wszystkie, stary_kod=False)


def test_zmiana_starego_kodu_ustawia_flage_bez_modulow(zk: ModuleType) -> None:
    assert zk.zakres(("eliczydlo/podatki/stawki.py",)) == zk.Zakres(moduly=(), stary_kod=True)


def test_zmiana_reguly_modulu_wchodzi_z_zaleznymi(zk: ModuleType) -> None:
    wynik = zk.zakres(("eliczydlo/moduly/rdzen/reguly.py",))
    assert wynik == zk.Zakres(moduly=("ksiegi", "pit", "rdzen", "zus"), stary_kod=False)


def test_zmiana_modulu_bez_regul_wchodzi_z_importujacymi(zk: ModuleType) -> None:
    # `ordynacja` ma tylko `podstawy.py`, więc nie ma reguł, ale `pcc` z niego importuje i jego przykłady na tym stoją.
    katalog = zk.PAKIET / "moduly" / "ordynacja"
    katalog.mkdir(parents=True)
    (katalog / "podstawy.py").write_text("OP_63_1 = 1\n", encoding="utf-8")
    _regula(zk.PAKIET, "pcc", "from eliczydlo.moduly.ordynacja.podstawy import OP_63_1\n")
    wynik = zk.zakres(("eliczydlo/moduly/ordynacja/podstawy.py",))
    assert wynik == zk.Zakres(moduly=("ordynacja", "pcc"), stary_kod=False)


def test_test_modulu_daje_modul_i_zalezne(zk: ModuleType) -> None:
    wynik = zk.zakres(("tests/moduly/pit/test_przyklady.py",))
    assert wynik == zk.Zakres(moduly=("ksiegi", "pit", "zus"), stary_kod=False)


def test_stary_test_ustawia_flage(zk: ModuleType) -> None:
    assert zk.zakres(("tests/test_zus_kedu_platnika.py",)) == zk.Zakres(moduly=(), stary_kod=True)


def test_nowy_test_silnika_nie_dotyka_modulow(zk: ModuleType) -> None:
    assert zk.zakres(("tests/silnik/baza/test_los.py",)) == zk.Zakres(moduly=(), stary_kod=False)


def test_kazdy_nowy_katalog_i_plik_z_uklad_trafia_do_biegu(zk: ModuleType) -> None:
    wynik = zk.sciezki_testow(())
    for katalog in NOWE_KATALOGI:
        if katalog != "moduly":
            assert f"tests/{katalog}" in wynik
    for plik in NOWE_PLIKI:
        assert f"tests/{plik}" in wynik


def test_katalog_modulow_wchodzi_tylko_dla_zmienionych_modulow(zk: ModuleType) -> None:
    assert "tests/moduly/pit" in zk.sciezki_testow(("pit",))
    assert "tests/moduly/zus" not in zk.sciezki_testow(("pit",))
    assert "tests/moduly" not in zk.sciezki_testow(("pit",))


def test_pliki_testow_wprost_w_modulach_wchodza_zawsze(zk: ModuleType) -> None:
    # Plik poza katalogiem modułu nie należy do żadnego modułu, więc bez tej reguły wspólny bieg by go pominął.
    luzne = sorted(plik.name for plik in (Path(__file__).resolve().parent / "moduly").glob("test_*.py"))
    assert luzne
    for plik in luzne:
        assert f"tests/moduly/{plik}" in zk.sciezki_testow(())


def test_bez_zmian_zakres_jest_pusty(zk: ModuleType) -> None:
    assert zk.zakres(()) == zk.Zakres(moduly=(), stary_kod=False)


def test_repozytorium_bez_modulow_daje_pusty_zakres(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    modul = _zaladuj()
    monkeypatch.setattr(modul, "PAKIET", tmp_path / "eliczydlo")
    assert modul.zakres(("silnik/kwoty.py", "przyklady/pit/prog/001.toml")) == modul.Zakres(
        moduly=("pit",), stary_kod=False
    )
    assert modul.zakres(("silnik/kwoty.py",)) == modul.Zakres(moduly=(), stary_kod=False)
