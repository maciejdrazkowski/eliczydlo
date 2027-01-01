"""Licencje czcionek w kole programu (`scripts/sprawdz_wzory.py`).

Każda czcionka `.ttf`, `.otf` albo `.woff2` pod `src/eliczydlo` ma w tym samym katalogu plik `LICENSE*` z tekstem
licencji SIL, a czcionka i ten plik pasują do `package-data` w `src/pyproject.toml`, czyli trafiają do koła.
Przypadki fikcyjne leżą w `tmp_path`, więc nic poza testem nie jest czytane.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
#: `scripts/` nie jest pakietem, więc skrypt ładuje się po ścieżce, tak jak w `test_scripts_sprawdz_wzory.py`.
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import sprawdz_wzory  # noqa: E402

KORZEN = sprawdz_wzory.KORZEN_ZRODEL
TEKST = sprawdz_wzory.TEKST_LICENCJI_CZCIONEK
WZORCE_FIKCYJNE = ("fikcyjne/czcionki/*",)


def _czcionka(pakiet: Path) -> Path:
    katalog = pakiet / "fikcyjne" / "czcionki"
    katalog.mkdir(parents=True)
    czcionka = katalog / "Fikcyjna-Regular.ttf"
    czcionka.write_bytes(b"fikcyjna czcionka")
    return czcionka


def test_czcionka_bez_licencji_jest_czerwona(tmp_path: Path) -> None:
    pakiet = tmp_path / "eliczydlo"
    czcionka = _czcionka(pakiet)
    assert sprawdz_wzory.problemy_czcionek(pakiet, WZORCE_FIKCYJNE) == [
        f"{czcionka.as_posix()}: brak pliku LICENSE* z tekstem \u201e{TEKST}\u201d w tym katalogu"
    ]


def test_licencja_bez_tekstu_sil_nie_wystarcza(tmp_path: Path) -> None:
    pakiet = tmp_path / "eliczydlo"
    czcionka = _czcionka(pakiet)
    (czcionka.parent / "LICENSE-Fikcyjna.txt").write_text("Fikcyjna licencja bez tekstu SIL.\n", encoding="utf-8")
    assert sprawdz_wzory.problemy_czcionek(pakiet, WZORCE_FIKCYJNE) == [
        f"{czcionka.as_posix()}: brak pliku LICENSE* z tekstem \u201e{TEKST}\u201d w tym katalogu"
    ]


def test_czcionka_z_licencja_jest_zielona_i_w_kole(tmp_path: Path) -> None:
    pakiet = tmp_path / "eliczydlo"
    czcionka = _czcionka(pakiet)
    (czcionka.parent / "LICENSE-Fikcyjna.txt").write_text(f"Fikcyjny nag\u0142\u00f3wek.\n{TEKST}\n", encoding="utf-8")
    assert sprawdz_wzory.problemy_czcionek(pakiet, WZORCE_FIKCYJNE) == []


def test_czcionka_z_licencja_poza_kolem_to_problem(tmp_path: Path) -> None:
    pakiet = tmp_path / "eliczydlo"
    czcionka = _czcionka(pakiet)
    licencja = czcionka.parent / "LICENSE-Fikcyjna.txt"
    licencja.write_text(f"Fikcyjny nag\u0142\u00f3wek.\n{TEKST}\n", encoding="utf-8")
    assert sprawdz_wzory.problemy_czcionek(pakiet, ()) == [
        f"{czcionka.as_posix()}: poza ko\u0142em, brak wzorca w package-data",
        f"{licencja.as_posix()}: poza ko\u0142em, brak wzorca w package-data",
    ]


def test_wzorce_kola_czytaja_package_data_z_pyproject(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[tool.setuptools.package-data]\neliczydlo = ["faktury/czcionki/*.ttf"]\n', encoding="utf-8")
    assert sprawdz_wzory.wzorce_kola(pyproject) == ("faktury/czcionki/*.ttf",)


def test_czcionki_programu_maja_licencje_i_sa_w_kole() -> None:
    pakiet = KORZEN / "eliczydlo"
    assert list(pakiet.rglob("*.ttf")), "w programie nie ma czcionek, test traci sens"
    assert sprawdz_wzory.problemy_czcionek(pakiet, sprawdz_wzory.wzorce_kola(KORZEN / "pyproject.toml")) == []
