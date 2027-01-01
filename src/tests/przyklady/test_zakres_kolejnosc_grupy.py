"""Zakres grupowego biegu i kolejność commitów na gałęzi (kontrakt FE, krok FE-3).

Drzewa są fikcyjne: zakres dostaje listę ścieżek, a kolejność działa na tymczasowym repozytorium git.
"""

from __future__ import annotations

import importlib.util
import subprocess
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


zakres_kroku = _zaladuj("zakres_kroku")
kolejnosc_galezi = _zaladuj("kolejnosc_galezi")


def test_przyklad_modulu_daje_modul_i_zalezne(monkeypatch: pytest.MonkeyPatch) -> None:
    # Moduł `vat` importuje `pit`, więc jego przykłady liczą się na kodzie `pit` i trafiają do zakresu.
    monkeypatch.setattr(zakres_kroku, "_moduly_pakietu", lambda: frozenset({"pit", "vat"}))
    monkeypatch.setattr(zakres_kroku, "_importujacy", lambda moduly: {"pit": {"vat"}})
    wynik = zakres_kroku.zakres(("przyklady/pit/termin_zaliczki_miesiecznej/001.toml",))
    assert wynik == zakres_kroku.Zakres(moduly=("pit", "vat"), stary_kod=False)


def test_zmiana_kodu_silnika_daje_wszystkie_moduly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zakres_kroku, "_moduly_pakietu", lambda: frozenset({"pit", "pcc"}))
    monkeypatch.setattr(zakres_kroku, "_importujacy", lambda moduly: {})
    wynik = zakres_kroku.zakres(("eliczydlo/silnik/kwoty.py",))
    assert wynik == zakres_kroku.Zakres(moduly=("pcc", "pit"), stary_kod=False)


def test_nieznana_sciezka_daje_wszystkie_moduly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zakres_kroku, "_moduly_pakietu", lambda: frozenset({"pit", "pcc"}))
    monkeypatch.setattr(zakres_kroku, "_importujacy", lambda moduly: {})
    wynik = zakres_kroku.zakres(("nieznane/cos.txt",))
    assert wynik == zakres_kroku.Zakres(moduly=("pcc", "pit"), stary_kod=False)


def test_stary_kod_pakietu_ustawia_flage() -> None:
    wynik = zakres_kroku.zakres(("eliczydlo/podatki/stawki.py",))
    assert wynik.stary_kod is True


def _git(cwd: Path, *argumenty: str) -> str:
    wynik = subprocess.run(
        [
            "git",
            "-c",
            "user.name=odbior",
            "-c",
            "user.email=odbior@example.test",
            "-c",
            "commit.gpgsign=false",
            *argumenty,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return wynik.stdout


def _commit(korzen: Path, opis: str, pliki: dict[str, str]) -> str:
    for sciezka, tresc in pliki.items():
        cel = korzen / "src" / sciezka
        cel.parent.mkdir(parents=True, exist_ok=True)
        cel.write_text(tresc, encoding="utf-8")
    _git(korzen, "add", "-A")
    _git(korzen, "commit", "-q", "-m", opis)
    return _git(korzen, "rev-parse", "HEAD").strip()


def _drzewo_z_kodem_i_przykladem(tmp_path: Path, opis_przykladu: str) -> tuple[Path, str]:
    """Baza, potem commit z kodem modułu `xyz`, potem commit z przykładem po kodzie."""
    korzen = tmp_path
    _git(korzen, "init", "-q")
    baza = _commit(korzen, "Start", {"README.txt": "start\n"})
    _commit(korzen, "Dodaj kod modułu xyz", {"eliczydlo/moduly/xyz/reguly.py": "x = 1\n"})
    _commit(
        korzen,
        opis_przykladu,
        {"przyklady/xyz/wzor/001.toml": "[sprawdzenie]\nsesja = \"s\"\n"},
    )
    return korzen, baza


def test_przyklad_po_kodzie_bez_przepisu_jest_czerwony(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    korzen, baza = _drzewo_z_kodem_i_przykladem(tmp_path, "Dodaj przykład xyz")
    monkeypatch.setattr(kolejnosc_galezi, "SRC", korzen / "src")
    naruszenia = kolejnosc_galezi.bledy(baza)
    assert len(naruszenia) == 1, naruszenia
    assert "przykłady zmienione po kodzie (xyz) bez linii `Przepis:" in naruszenia[0]


def test_przyklad_po_kodzie_z_linia_przepis_jest_zielony(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    korzen, baza = _drzewo_z_kodem_i_przykladem(
        tmp_path, "Dodaj przykład xyz\n\nPrzepis: DU/1991/350 art. 44 ust. 6"
    )
    monkeypatch.setattr(kolejnosc_galezi, "SRC", korzen / "src")
    assert kolejnosc_galezi.bledy(baza) == ()
