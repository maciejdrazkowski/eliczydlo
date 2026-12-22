"""Opis wydania GitHub: `src/scripts/notka_wydania.py` bierze sekcję wersji z CHANGELOG.md."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SKRYPT = REPO / "src" / "scripts" / "notka_wydania.py"
CHANGELOG = REPO / "CHANGELOG.md"
PYPROJECT = REPO / "src" / "pyproject.toml"
SHA = "0123456789abcdef0123456789abcdef01234567"


def _zaladuj() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("notka_wydania", SKRYPT)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules["notka_wydania"] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


notka = _zaladuj()

PRZYKLAD = """# Historia zmian

## Nieopublikowane

### Dodano

- wpis nieopublikowany, nie trafia do wydania 0.2.0

## 0.2.0 (2026-12-XX)

### Najważniejsze zmiany

- pierwszy punkt
- drugi punkt

### Naprawiono

- poprawka

## 0.1.0

Pierwsze wydanie.
"""


def test_notka_ma_tresc_sekcji_bez_naglowka_i_bez_nastepnej_wersji() -> None:
    wynik = notka.zloz_notke(PRZYKLAD, "v0.2.0", SHA)

    assert wynik.startswith("### Najważniejsze zmiany\n\n- pierwszy punkt\n- drugi punkt\n")
    assert "### Naprawiono\n\n- poprawka" in wynik
    assert "## 0.2.0" not in wynik
    assert "Pierwsze wydanie." not in wynik


def test_notka_pomija_nieopublikowane() -> None:
    wynik = notka.zloz_notke(PRZYKLAD, "v0.2.0", SHA)

    assert "nie trafia do wydania" not in wynik
    assert "Nieopublikowane" not in wynik


def test_stopka_ma_tag_i_sha_commita() -> None:
    wynik = notka.zloz_notke(PRZYKLAD, "v0.2.0", SHA)

    assert wynik.endswith(
        f"---\n\nKod wydania: commit `{SHA}` (tag `v0.2.0`). Instalator Windows, paczka Linux "
        "i serwer z `git checkout v0.2.0` pochodzą z tego commita.\n"
    )


def test_brak_sekcji_wersji_to_odmowa() -> None:
    with pytest.raises(notka.BladNotki, match="nie ma sekcji ## 0.3.0"):
        notka.zloz_notke(PRZYKLAD, "v0.3.0", SHA)


def test_pusta_sekcja_wersji_to_odmowa() -> None:
    pusta = "## 0.2.0 (2026-12-XX)\n\n## 0.1.0\n\nPierwsze.\n"

    with pytest.raises(notka.BladNotki, match="jest pusta"):
        notka.zloz_notke(pusta, "v0.2.0", SHA)


def test_tag_bez_v_albo_z_krotkim_numerem_to_odmowa() -> None:
    for tag in ("0.2.0", "v0.2", "v0.2.0-rc1", "release-0.2.0"):
        with pytest.raises(notka.BladNotki, match="nie ma formy vX.Y.Z"):
            notka.zloz_notke(PRZYKLAD, tag, SHA)


@pytest.mark.parametrize("sha", ["", "0123", SHA.upper(), SHA + "0"])
def test_sha_inny_niz_czterdziesci_znakow_to_odmowa(sha: str) -> None:
    with pytest.raises(notka.BladNotki, match="SHA"):
        notka.zloz_notke(PRZYKLAD, "v0.2.0", sha)


PYPROJECT_0_2_0 = '[project]\nname = "eliczydlo"\nversion = "0.2.0"\n'


def _pyproject(tmp_path: Path, wersja: str) -> Path:
    plik = tmp_path / "pyproject.toml"
    plik.write_text(f'[project]\nname = "eliczydlo"\nversion = "{wersja}"\n', encoding="utf-8")
    return plik


def test_wersja_z_pyproject_to_pole_project_version() -> None:
    assert notka.wersja_z_pyproject(PYPROJECT_0_2_0) == "0.2.0"


def test_pyproject_bez_wersji_to_odmowa() -> None:
    with pytest.raises(notka.BladNotki, match="nie ma czytelnej wersji"):
        notka.wersja_z_pyproject('[project]\nname = "eliczydlo"\n')


def test_tag_inny_niz_pyproject_to_odmowa() -> None:
    # Tag v0.2.1 z własną sekcją w CHANGELOG, a pyproject nadal 0.2.0: wydanie nie może nazwać się cudzym numerem.
    with pytest.raises(notka.BladNotki, match=r"nie zgadza się z wersją w pyproject.toml \(0.2.0\)"):
        notka.sprawdz_zgodnosc_wersji("v0.2.1", PYPROJECT_0_2_0)


def test_tag_zgodny_z_pyproject_przechodzi() -> None:
    notka.sprawdz_zgodnosc_wersji("v0.2.0", PYPROJECT_0_2_0)


def test_prawdziwy_pyproject_ma_sekcje_w_changelog() -> None:
    wersja = notka.wersja_z_pyproject(PYPROJECT.read_text(encoding="utf-8"))

    assert notka.wyciagnij_sekcje(CHANGELOG.read_text(encoding="utf-8"), wersja)


def test_prawdziwy_changelog_ma_sekcje_wydania_0_2_0() -> None:
    tekst = CHANGELOG.read_text(encoding="utf-8")

    assert notka.wyciagnij_sekcje(tekst, "0.2.0").startswith("### Najważniejsze zmiany")
    assert notka.wyciagnij_sekcje(tekst, "0.1.0").startswith("Pierwsze wydanie:")


def test_skrypt_z_wiersza_polecen_zwraca_kod_1_i_komunikat(tmp_path: Path) -> None:
    plik = tmp_path / "CHANGELOG.md"
    plik.write_text(PRZYKLAD, encoding="utf-8")

    wynik = subprocess.run(
        [
            sys.executable,
            str(SKRYPT),
            "--tag",
            "v0.9.0",
            "--sha",
            SHA,
            "--changelog",
            str(plik),
            "--pyproject",
            str(_pyproject(tmp_path, "0.9.0")),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert wynik.returncode == 1
    assert wynik.stdout == ""
    assert "w CHANGELOG nie ma sekcji ## 0.9.0" in wynik.stderr


def test_skrypt_odmawia_tagu_z_wersja_inna_niz_pyproject(tmp_path: Path) -> None:
    # Sekcja ## 0.2.1 istnieje, więc odmowa idzie z porównania z pyproject, a nie z braku sekcji.
    plik = tmp_path / "CHANGELOG.md"
    plik.write_text(PRZYKLAD + "\n## 0.2.1\n\n- poprawka\n", encoding="utf-8")

    wynik = subprocess.run(
        [
            sys.executable,
            str(SKRYPT),
            "--tag",
            "v0.2.1",
            "--sha",
            SHA,
            "--changelog",
            str(plik),
            "--pyproject",
            str(_pyproject(tmp_path, "0.2.0")),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert wynik.returncode == 1
    assert wynik.stdout == ""
    assert "nie zgadza się z wersją w pyproject.toml (0.2.0)" in wynik.stderr


def test_skrypt_z_wiersza_polecen_drukuje_notke(tmp_path: Path) -> None:
    plik = tmp_path / "CHANGELOG.md"
    plik.write_text(PRZYKLAD, encoding="utf-8")

    wynik = subprocess.run(
        [
            sys.executable,
            str(SKRYPT),
            "--tag",
            "v0.2.0",
            "--sha",
            SHA,
            "--changelog",
            str(plik),
            "--pyproject",
            str(_pyproject(tmp_path, "0.2.0")),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout == notka.zloz_notke(PRZYKLAD, "v0.2.0", SHA)


def test_wersja_pyproject_zgadza_sie_z_wersja_programu() -> None:
    # Wersja jest zapisana dwa razy: w pyproject (instalator, tag, paczka Linuksa) i jako `__version__`
    # (`--version`, O programie, aktualizacje, pliki KEDU ZUS). Rozjazd to program raportujący starą wersję
    # po wydaniu nowej, więc test go odmawia (C270#5).
    from eliczydlo import __version__

    assert notka.wersja_z_pyproject(PYPROJECT.read_text(encoding="utf-8")) == __version__
