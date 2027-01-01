"""Kolejność commitów na gałęzi grupy: `scripts/kolejnosc_galezi.py`.

Każdy test buduje fikcyjne repozytorium git w katalogu tymczasowym z gałęzią `main`
i gałęzią roboczą, potem sprawdza naruszenia z `bledy("main")`.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

_SRODOWISKO = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}

SPRAWDZONY = "[sprawdzenie]\nwynik = 1\n"
BEZ_SPRAWDZENIA = "wynik = 2\n"
REGULA = "WYBORY = ()\n"
PRZEPIS = "Dodaje przykład\n\nPrzepis: DU/2026/1213 § 1"


def _zaladuj() -> ModuleType:
    """`scripts/` nie jest pakietem; skrypt ładujemy po ścieżce."""
    specyfikacja = importlib.util.spec_from_file_location("kolejnosc_galezi", SCIEZKA_SCRIPTS / "kolejnosc_galezi.py")
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    sys.modules["kolejnosc_galezi"] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


def _git(repo: Path, *argumenty: str) -> None:
    subprocess.run(["git", *argumenty], cwd=repo, check=True, capture_output=True, env=_SRODOWISKO)


def _commit(repo: Path, pliki: dict[str, str], opis: str) -> None:
    for nazwa, tresc in pliki.items():
        sciezka = repo / nazwa
        sciezka.parent.mkdir(parents=True, exist_ok=True)
        sciezka.write_text(tresc, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", opis)


@pytest.fixture
def kg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """Moduł skryptu, którego `SRC` wskazuje na katalog tymczasowego repozytorium."""
    modul = _zaladuj()
    monkeypatch.setattr(modul, "SRC", tmp_path)
    return modul


@pytest.fixture
def repo(kg: ModuleType, tmp_path: Path) -> Path:
    """Repozytorium z `main`, na którym leży commit z przykładem `pit/prog/001` i gałąź `grupa-test`."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, {"przyklady/pit/prog/001.toml": SPRAWDZONY}, "Baza")
    _git(tmp_path, "checkout", "-q", "-b", "grupa-test")
    return tmp_path


def test_zielona_galaz_bez_naruszen(kg: ModuleType, repo: Path) -> None:
    _commit(repo, {"eliczydlo/moduly/pit/reguly.py": REGULA}, "Dodaje regułę")
    _commit(repo, {"przyklady/pit/prog/002.toml": "wynik = 3\n"}, PRZEPIS)
    assert kg.bledy("main") == ()


def test_przyklad_po_kodzie_bez_linii_przepis_jest_czerwony(kg: ModuleType, repo: Path) -> None:
    _commit(repo, {"eliczydlo/moduly/pit/reguly.py": REGULA}, "Dodaje regułę")
    _commit(repo, {"przyklady/pit/prog/002.toml": "wynik = 3\n"}, "Dodaje przykład")
    wynik = kg.bledy("main")
    assert len(wynik) == 1
    assert "Przepis" in wynik[0]


def test_przyklad_bez_sprawdzenia_przed_kodem_jest_czerwony(kg: ModuleType, repo: Path) -> None:
    _commit(repo, {"przyklady/pit/prog/002.toml": BEZ_SPRAWDZENIA}, "Dodaje przykład")
    _commit(repo, {"eliczydlo/moduly/pit/reguly.py": REGULA}, "Dodaje regułę")
    wynik = kg.bledy("main")
    assert len(wynik) == 1
    assert "002.toml" in wynik[0]


def test_kod_i_przyklad_w_jednym_commicie_jest_czerwony(kg: ModuleType, repo: Path) -> None:
    _commit(
        repo,
        {"eliczydlo/moduly/pit/reguly.py": REGULA, "przyklady/pit/prog/002.toml": SPRAWDZONY},
        "Dodaje regułę i przykład",
    )
    wynik = kg.bledy("main")
    assert len(wynik) == 1
    assert "w jednym commicie" in wynik[0]


def test_galaz_bez_commitow_jest_zgodna(kg: ModuleType, repo: Path) -> None:
    assert kg.bledy("HEAD") == ()


def test_repozytorium_bez_modulow_zielone_z_komunikatem(
    kg: ModuleType, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Bez katalogu `eliczydlo/moduly` nie ma kodu do pilnowania: bieg jest zielony i mówi to wprost
    _commit(repo, {"przyklady/pit/prog/002.toml": SPRAWDZONY}, "Dodaje przykład")
    assert kg.main(["--baza", "main"]) == 0
    assert "Kolejność commitów zgodna z regułami." in capsys.readouterr().out


@pytest.fixture
def kg_src(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ModuleType:
    """Moduł skryptu, którego `SRC` to podkatalog `src/` repozytorium, tak jak w prawdziwym układzie."""
    modul = _zaladuj()
    (tmp_path / "src").mkdir()
    monkeypatch.setattr(modul, "SRC", tmp_path / "src")
    return modul


@pytest.fixture
def repo_src(kg_src: ModuleType, tmp_path: Path) -> Path:
    """Repozytorium z `src/` w środku: `main` z przykładem i gałąź `grupa-test`."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, {"src/przyklady/pit/prog/001.toml": SPRAWDZONY}, "Baza")
    _git(tmp_path, "checkout", "-q", "-b", "grupa-test")
    return tmp_path


@pytest.mark.parametrize("regula", ["eliczydlo/moduly/pit/reguly.py", "eliczydlo/moduly/pit/reguly_x.py"])
def test_kod_modulu_i_przyklad_w_jednym_commicie_przy_src_w_srodku_jest_czerwony(
    kg_src: ModuleType, repo_src: Path, regula: str
) -> None:
    # Bez `--relative` ścieżki miałyby prefiks `src/` i nie pasowałyby do wzorca kodu. `reguly_x.py` też jest kodem.
    _commit(
        repo_src,
        {f"src/{regula}": REGULA, "src/przyklady/pit/prog/002.toml": SPRAWDZONY},
        "Dodaje regułę i przykład",
    )
    wynik = kg_src.bledy("main")
    assert len(wynik) == 1
    assert "w jednym commicie" in wynik[0]
