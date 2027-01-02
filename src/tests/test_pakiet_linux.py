"""Instalator Linux: `src/packaging/linux/` i `.github/workflows/instalator-linux.yml`.

Pełny cykl (instalacja z sieci, Python 3.14, biblioteki Qt, okno GTK) biegnie w `instalator-linux.yml` na
`ubuntu-24.04`, Debianie 13 i Ubuntu 26.04 (kontenery). Tu sprawdzamy to, co da się sprawdzić bez sieci i bez Qt,
na fałszywym katalogu domowym:

- odinstalowanie usuwa program, polecenia, skróty i environment.d, a zostawia config i dane;
- instalator odmawia przed jakimkolwiek zapisem: bez python3.14 i uv, z niezatwierdzonymi zmianami;
- funkcje instalatora (dowiązanie biezace, sprzątanie wydań, polecenia, okno bez pakietów) działają na
  fałszywym układzie katalogów, bo `instaluj.sh` po `source` nie uruchamia `main`;
- nazwa zmiennej configu jest czytana z kodu, nie wpisana w skryptach ani w workflow;
- workflow jest tylko wołany z `grupa.yml`, nie deklaruje `permissions` i ma kroki testu w tej kolejności.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
KATALOG = REPO / "src" / "packaging" / "linux"
INSTALUJ = KATALOG / "instaluj.sh"
ODINSTALUJ = KATALOG / "odinstaluj.sh"
TEST_INSTALATORA = KATALOG / "test_instalatora.sh"
WSPOLNE = KATALOG / "wspolne.sh"
PACZKA = KATALOG / "paczka.sh"
WORKFLOW = REPO / ".github" / "workflows" / "instalator-linux.yml"
GRUPA = REPO / ".github" / "workflows" / "grupa.yml"
TESTS_YML = REPO / ".github" / "workflows" / "tests.yml"
SKRYPTY = (INSTALUJ, ODINSTALUJ, TEST_INSTALATORA, WSPOLNE, PACZKA)

BASH = shutil.which("bash")
GIT = shutil.which("git")

pytestmark = pytest.mark.skipif(
    BASH is None or GIT is None or os.name != "posix",
    reason="instalator Linux działa tylko na POSIX z bash i git",
)


def _srodowisko(dom: Path, **dodatki: str) -> dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(dom)
    # Narzędzia XDG czytają katalogi z konfiguracji użytkownika: izolujemy je od prawdziwego konta.
    env["XDG_CONFIG_HOME"] = str(dom / ".config")
    env["XDG_DATA_HOME"] = str(dom / ".local" / "share")
    env.update(dodatki)
    return env


def _plik(sciezka: Path, tresc: str = "") -> None:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_text(tresc, encoding="utf-8", newline="\n")


def _funkcja(dom: Path, kod: str) -> subprocess.CompletedProcess[str]:
    """Uruchamia `kod` po `source instaluj.sh` (bez `main`) w fałszywym domu."""
    skrypt = f'source "{INSTALUJ}"\n{kod}\n'
    return subprocess.run(
        [BASH, "-c", skrypt],
        env=_srodowisko(dom, PATH=os.environ.get("PATH", "")),
        capture_output=True,
        text=True,
        check=False,
    )


# --------------------------------------------------------------------------
# Odinstalowanie: program znika, config i dane zostają
# --------------------------------------------------------------------------


def test_odinstaluj_usuwa_program_skroty_i_environment_d_a_zostawia_dane(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    program = dom / ".local" / "lib" / "eliczydlo"
    _plik(program / "wydanie-aaaaaaaaaaaa" / "venv" / "bin" / "python", "#!/bin/false\n")
    _plik(program / "wydanie-aaaaaaaaaaaa" / "okno" / "bin" / "python", "#!/bin/false\n")
    (program / "biezace").symlink_to("wydanie-aaaaaaaaaaaa")
    _plik(dom / ".local" / "bin" / "eliczydlo", "#!/usr/bin/env bash\n")
    _plik(dom / ".local" / "bin" / "eliczydlo-okno", "#!/usr/bin/env bash\n")
    _plik(dom / ".local" / "share" / "applications" / "eliczydlo.desktop", "[Desktop Entry]\n")
    _plik(dom / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "eliczydlo.svg", "<svg/>\n")
    _plik(dom / ".config" / "environment.d" / "eliczydlo.conf", "ELICZYDLO_CONFIG=x\n")
    _plik(dom / "Desktop" / "eliczydlo.desktop", "[Desktop Entry]\n")
    config = dom / ".local" / "share" / "eliczydlo" / "config.toml"
    baza = dom / ".local" / "share" / "eliczydlo" / "dane" / "eliczydlo.db"
    _plik(config, "[firma]\n")
    _plik(baza, "baza\n")

    wynik = subprocess.run(
        [BASH, str(ODINSTALUJ)],
        env=_srodowisko(dom, PATH=os.environ.get("PATH", "")),
        capture_output=True,
        text=True,
        check=False,
    )

    assert wynik.returncode == 0, wynik.stderr
    assert not program.exists()
    assert not (dom / ".local" / "bin" / "eliczydlo").exists()
    assert not (dom / ".local" / "bin" / "eliczydlo-okno").exists()
    assert not (dom / ".local" / "share" / "applications" / "eliczydlo.desktop").exists()
    assert not (dom / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "eliczydlo.svg").exists()
    assert not (dom / ".config" / "environment.d" / "eliczydlo.conf").exists()
    if shutil.which("xdg-user-dir"):
        # Skrót na pulpicie jest częścią programu, więc znika razem z nim (pulpit wskazuje $HOME/Desktop).
        assert not (dom / "Desktop" / "eliczydlo.desktop").exists()
    assert config.read_text(encoding="utf-8") == "[firma]\n"
    assert baza.read_text(encoding="utf-8") == "baza\n"


# --------------------------------------------------------------------------
# Instalator odmawia przed zapisem
# --------------------------------------------------------------------------


def _repo_z_checkoutem(tmp_path: Path) -> Path:
    """Repozytorium git z plikami, których szuka instalator (`src/pyproject.toml`, `wspolne.sh`)."""
    repo = tmp_path / "repo"
    _plik(repo / "src" / "pyproject.toml", '[project]\nname = "eliczydlo"\n')
    _plik(repo / "src" / "packaging" / "linux" / "wspolne.sh", WSPOLNE.read_text(encoding="utf-8"))
    tozsamosc = {
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@invalid.example",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@invalid.example",
    }
    srodowisko = dict(os.environ, **tozsamosc)
    subprocess.run([GIT, "init", "-q", str(repo)], env=srodowisko, check=True)
    subprocess.run([GIT, "-C", str(repo), "add", "-A"], env=srodowisko, check=True)
    subprocess.run([GIT, "-C", str(repo), "commit", "-q", "-m", "początek"], env=srodowisko, check=True)
    return repo


def _path_bez_pythona(tmp_path: Path, pomijane: frozenset[str] = frozenset({"python3.14", "uv", "uvx"})) -> Path:
    """Katalog z dowiązaniami do wszystkiego z /usr/bin i /bin oprócz `pomijane` (domyślnie python3.14 i uv)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for katalog in (Path("/usr/bin"), Path("/bin")):
        if not katalog.is_dir():
            continue
        for wpis in katalog.iterdir():
            if wpis.name in pomijane or (bin_ / wpis.name).exists():
                continue
            (bin_ / wpis.name).symlink_to(wpis)
    return bin_


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root przechodzi odmowę wcześniej")
def test_instaluj_odmawia_bez_python314_i_uv_bez_zapisu(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    dom.mkdir()
    repo = _repo_z_checkoutem(tmp_path)
    bin_ = _path_bez_pythona(tmp_path)

    wynik = subprocess.run(
        [BASH, str(INSTALUJ), str(repo)],
        env=_srodowisko(dom, PATH=str(bin_)),
        capture_output=True,
        text=True,
        check=False,
    )

    assert wynik.returncode != 0
    assert "brak python3.14 w PATH i brak uv" in wynik.stderr
    assert not (dom / ".local").exists(), "odmowa ma nastąpić przed jakimkolwiek zapisem w katalogu domowym"


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root przechodzi odmowę wcześniej")
def test_instaluj_odmawia_z_niezatwierdzonymi_zmianami(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    dom.mkdir()
    repo = _repo_z_checkoutem(tmp_path)
    (repo / "src" / "pyproject.toml").write_text('[project]\nname = "zmieniony"\n', encoding="utf-8", newline="\n")

    wynik = subprocess.run(
        [BASH, str(INSTALUJ), str(repo)],
        env=_srodowisko(dom),
        capture_output=True,
        text=True,
        check=False,
    )

    assert wynik.returncode != 0
    assert "niezatwierdzone zmiany" in wynik.stderr
    assert not (dom / ".local").exists()


# --------------------------------------------------------------------------
# Wydania: dowiązanie biezace, sprzątanie, polecenia, okno
# --------------------------------------------------------------------------


def test_przelacz_zostawia_biezace_i_poprzednie_a_sprzata_reszte(tmp_path: Path) -> None:
    """Układ z wydania 0.2.1 (venv-*, dowiązanie venv) i dwa wydania: po przełączeniu zostaje bieżące i poprzednie."""
    dom = tmp_path / "dom"
    program = dom / ".local" / "lib" / "eliczydlo"
    for nazwa in ("wydanie-aaaaaaaaaaaa", "wydanie-bbbbbbbbbbbb", "wydanie-cccccccccccc"):
        _plik(program / nazwa / "venv" / "bin" / "python", "#!/bin/false\n")
    (program / "biezace").symlink_to("wydanie-aaaaaaaaaaaa")
    _plik(program / "venv-dawny" / "bin" / "python", "#!/bin/false\n")
    (program / "venv").symlink_to("venv-dawny")

    wynik = _funkcja(dom, "przelacz_biezace wydanie-cccccccccccc\nsprzataj_wydania wydanie-cccccccccccc")

    assert wynik.returncode == 0, wynik.stderr
    assert "biezace -> wydanie-cccccccccccc" in wynik.stdout
    assert (program / "biezace").readlink() == Path("wydanie-cccccccccccc")
    assert (program / "poprzednie").read_text(encoding="utf-8").strip() == "wydanie-aaaaaaaaaaaa"
    assert (program / "wydanie-aaaaaaaaaaaa").is_dir()
    assert not (program / "wydanie-bbbbbbbbbbbb").exists()
    assert not (program / "venv-dawny").exists()
    assert not (program / "venv").is_symlink()


def test_ponowne_przelaczenie_na_to_samo_wydanie_nie_rusza_poprzedniego(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    program = dom / ".local" / "lib" / "eliczydlo"
    for nazwa in ("wydanie-aaaaaaaaaaaa", "wydanie-cccccccccccc"):
        _plik(program / nazwa / "venv" / "bin" / "python", "#!/bin/false\n")
    (program / "biezace").symlink_to("wydanie-cccccccccccc")
    _plik(program / "poprzednie", "wydanie-aaaaaaaaaaaa\n")

    wynik = _funkcja(dom, "przelacz_biezace wydanie-cccccccccccc\nsprzataj_wydania wydanie-cccccccccccc")

    assert wynik.returncode == 0, wynik.stderr
    assert "biezace ->" not in wynik.stdout
    assert (program / "poprzednie").read_text(encoding="utf-8").strip() == "wydanie-aaaaaaaaaaaa"
    assert (program / "wydanie-aaaaaaaaaaaa").is_dir()


def test_sprzataj_zostawia_wydanie_z_dzialajacym_procesem(tmp_path: Path) -> None:
    """Proces z venv wydania (argv zawiera ścieżkę `venv/bin/python`) blokuje usunięcie tego wydania."""
    dom = tmp_path / "dom"
    program = dom / ".local" / "lib" / "eliczydlo"
    for nazwa in ("wydanie-aaaaaaaaaaaa", "wydanie-bbbbbbbbbbbb", "wydanie-cccccccccccc"):
        _plik(program / nazwa / "venv" / "bin" / "python", "#!/bin/false\n")
    (program / "biezace").symlink_to("wydanie-cccccccccccc")
    uzywany = program / "wydanie-bbbbbbbbbbbb" / "venv" / "bin" / "python"
    uzywany.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8", newline="\n")
    uzywany.chmod(0o755)

    proces = subprocess.Popen([str(uzywany)])
    try:
        wynik = _funkcja(dom, "sprzataj_wydania wydanie-cccccccccccc")
    finally:
        proces.kill()
        proces.wait()

    assert wynik.returncode == 0, wynik.stderr
    assert "zostawiam wydanie-bbbbbbbbbbbb" in wynik.stdout
    assert (program / "wydanie-bbbbbbbbbbbb").is_dir()
    assert not (program / "wydanie-aaaaaaaaaaaa").exists()


def test_nazwa_wydania_nie_nadpisuje_istniejacego_katalogu(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    _plik(dom / ".local" / "lib" / "eliczydlo" / "wydanie-aaaaaaaaaaaa" / "venv" / "bin" / "python", "")

    wynik = _funkcja(dom, "wolna_nazwa_wydania wydanie-aaaaaaaaaaaa")

    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout == "wydanie-aaaaaaaaaaaa-2\n"


def test_gotowe_wydanie_wymaga_tego_samego_sha(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    wydanie = dom / ".local" / "lib" / "eliczydlo" / "wydanie-aaaaaaaaaaaa"
    _plik(wydanie / "WERSJA", "1" * 40 + "\n")

    wynik = _funkcja(dom, f'wydanie_gotowe "{wydanie}" {"b" * 40} && echo tak || echo nie')

    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout == "nie\n"


def test_polecenie_okna_rozwija_biezace_i_wskazuje_wybor(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    program = dom / ".local" / "lib" / "eliczydlo"
    _plik(program / "wydanie-aaaaaaaaaaaa" / "venv" / "bin" / "python", "#!/bin/false\n")
    (program / "biezace").symlink_to("wydanie-aaaaaaaaaaaa")
    polecenie = tmp_path / "eliczydlo-okno"

    wynik = _funkcja(dom, f'ZMIENNA_CONFIG=ELICZYDLO_KONFIG_TESTOWY\nnapisz_polecenie "{polecenie}" eliczydlo.okno.wybor')

    assert wynik.returncode == 0, wynik.stderr
    tekst = polecenie.read_text(encoding="utf-8")
    assert tekst.startswith("#!/usr/bin/env bash\n")
    assert "export PYTHONSAFEPATH=1\n" in tekst
    assert f'export ELICZYDLO_KONFIG_TESTOWY="${{ELICZYDLO_KONFIG_TESTOWY:-{dom / ".local/share/eliczydlo/config.toml"}}}"' in tekst
    assert f'exec "$(readlink -f {program / "biezace"})/venv/bin/python" -m eliczydlo.okno.wybor "$@"' in tekst
    assert polecenie.stat().st_mode & 0o777 == 0o755


def test_bez_pakietow_okna_wydanie_powstaje_bez_okna_i_podpowiada_apt(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    wydanie = dom / ".local" / "lib" / "eliczydlo" / "wydanie-aaaaaaaaaaaa"
    _plik(wydanie / "venv" / "bin" / "python", "#!/bin/false\n")

    wynik = _funkcja(dom, f'PYTHON_SYSTEMOWY=/nieistnieje/python3\nuzupelnij_okno "{wydanie}"')

    assert wynik.returncode == 0, wynik.stderr
    assert not (wydanie / "okno").exists()
    assert "brak pakietów okna" in wynik.stdout
    assert "sudo apt install python3-venv python3-gi gir1.2-webkit2-4.1" in wynik.stdout


# --------------------------------------------------------------------------
# Workflow i dokumenty
# --------------------------------------------------------------------------


def test_workflow_tylko_wolany_z_grupy_bez_uprawnien_i_trzy_cele() -> None:
    tekst = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^on:\n  workflow_call:\n", tekst, re.M)
    assert "  push:" not in tekst
    assert "  workflow_dispatch:" not in tekst
    assert not re.search(r"^permissions:", tekst, re.M)
    assert not re.search(r"^    permissions:", tekst, re.M)
    assert "group: instalator-linux-${{ github.ref }}" in tekst
    assert "runs-on: ubuntu-24.04" in tekst
    assert "kontener: debian:13" in tekst
    assert "kontener: ubuntu:26.04" in tekst
    assert 'python-version: "3.14"' in tekst
    assert "actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1 # v6.3.0" in tekst


def test_workflow_wola_kroki_testu_w_kolejnosci() -> None:
    tekst = WORKFLOW.read_text(encoding="utf-8")
    wywolania = re.findall(r"test_instalatora\.sh ([\w-]+)", tekst)
    assert wywolania == ["instaluj", "bez-pulpitu", "dymny", "nawierzch", "zastany", "odinstaluj", "paczka"]


def test_grupa_uruchamia_instalator_linux_poza_tagiem_i_publikuje_z_taga() -> None:
    tekst = GRUPA.read_text(encoding="utf-8")
    poza = tekst.split("\n  instalator-linux:\n", 1)[1].split("\n\n", 1)[0]
    assert "if: github.ref_type != 'tag'" in poza
    assert "contents: read" in poza
    assert "uses: ./.github/workflows/instalator-linux.yml" in poza
    publikacja = tekst.split("\n  instalator-linux-publikacja:\n", 1)[1].split("\n\n", 1)[0]
    assert "if: github.ref_type == 'tag'" in publikacja
    assert "contents: write" in publikacja
    assert "- przeniesienie" in publikacja
    assert "uses: ./.github/workflows/instalator-linux.yml" in publikacja
    assert "      - instalator-linux-publikacja\n" in tekst
    assert 'oczekiwane["instalator-linux"] = "skipped" if tag else "success"' in tekst
    assert 'oczekiwane["instalator-linux-publikacja"] = "success" if tag else "skipped"' in tekst


def test_workflow_instalatora_linux_jest_na_liscie_filtra_tests_yml() -> None:
    assert "      - .github/workflows/instalator-linux.yml\n" in TESTS_YML.read_text(encoding="utf-8")


def test_wydanie_czeka_na_zielony_tests_yml_dla_tego_commita() -> None:
    """Ta sama bramka co w `instalator-windows.yml`: tag nie uruchamia `tests.yml`,
    więc zadanie `wydanie` sprawdza wynik tego biegu dla dokładnie tego commita.

    MUTACJA-DOWOD: usunięcie bramki z zadania `wydanie` czerwieni ten test."""
    wydanie = WORKFLOW.read_text(encoding="utf-8").split("\n  wydanie:\n", 1)[1]
    assert "if: github.ref_type == 'tag'" in wydanie.split("    steps:", 1)[0]
    assert wydanie.index("tests.yml/runs?head_sha=$GITHUB_SHA") < wydanie.index(
        "- name: Pobranie repozytorium"
    )


def test_dokumenty_linkuja_instalacje_linux() -> None:
    assert (REPO / "docs" / "INSTALACJA-LINUX.md").is_file()
    assert "docs/INSTALACJA-LINUX.md" in (REPO / "README.md").read_text(encoding="utf-8")
    assert "src/packaging/linux/" in (REPO / "docs" / "reguly" / "uklad-repozytorium.md").read_text(encoding="utf-8")


def test_filtr_tests_yml_obejmuje_pliki_czytane_przez_testy() -> None:
    # Push na main zmieniający tylko te pliki ma uruchomić testy, które je czytają.
    tekst = TESTS_YML.read_text(encoding="utf-8")
    for sciezka in (
        "docs/INSTALACJA-SERWERA.md",
        "docs/INSTALACJA-WINDOWS.md",
        "docs/INSTALACJA-LINUX.md",
        ".github/workflows/serwer.yml",
        "README.md",
        "AGENTS.md",
        "CHANGELOG.md",
    ):
        assert f"      - {sciezka}\n" in tekst, sciezka


# --------------------------------------------------------------------------
# Nazwa zmiennej configu: jedno źródło w kodzie
# --------------------------------------------------------------------------


def test_nazwa_zmiennej_configu_nie_jest_wpisana_w_skryptach_ani_w_workflow() -> None:
    for plik in (*SKRYPTY, WORKFLOW):
        assert "ELICZYDLO_CONFIG" not in plik.read_text(encoding="utf-8"), plik.name


def test_instalator_czyta_nazwe_zmiennej_z_kodu() -> None:
    tekst = INSTALUJ.read_text(encoding="utf-8")
    assert "from eliczydlo.core.config import ZMIENNA_SRODOWISKOWA_CONFIG" in tekst
    assert "ZMIENNA_SRODOWISKOWA_CONFIG" in WORKFLOW.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# Skrypty: format i zabezpieczenia powłoki
# --------------------------------------------------------------------------


@pytest.mark.parametrize("skrypt", SKRYPTY, ids=lambda p: p.name)
def test_skrypt_ma_lf_shebang_i_tryb_strict(skrypt: Path) -> None:
    surowy = skrypt.read_bytes()
    assert b"\r" not in surowy, "końce linii: LF (test_konce_linii)"
    assert surowy.endswith(b"\n")
    assert surowy.startswith(b"#!/usr/bin/env bash\n") or skrypt == WSPOLNE
    if skrypt != WSPOLNE:
        assert "set -euo pipefail" in surowy.decode("utf-8")


@pytest.mark.parametrize("skrypt", SKRYPTY, ids=lambda p: p.name)
def test_skrypt_przechodzi_kontrole_skladni_bash(skrypt: Path) -> None:
    wynik = subprocess.run([BASH, "-n", str(skrypt)], capture_output=True, text=True, check=False)
    assert wynik.returncode == 0, wynik.stderr


def test_katalog_pulpitu_bez_katalogu_w_domu_jest_pusty(tmp_path: Path) -> None:
    # Czysty runner nie ma sesji graficznej: xdg-user-dir wskazuje $HOME/Desktop, którego nie ma, więc skrót
    # na pulpicie się nie tworzy (instalator wtedy tylko informuje, że skrót jest w menu).
    dom = tmp_path / "dom"
    dom.mkdir()
    wynik = subprocess.run(
        [BASH, "-c", f'source "{WSPOLNE}"; katalog_pulpitu'],
        env=_srodowisko(dom, PATH=os.environ.get("PATH", "")),
        capture_output=True,
        text=True,
        check=False,
    )
    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout == ""


@pytest.mark.skipif(shutil.which("xdg-user-dir") is None, reason="brak xdg-user-dir")
def test_katalog_pulpitu_z_katalogiem_wskazuje_desktop(tmp_path: Path) -> None:
    dom = tmp_path / "dom"
    (dom / "Desktop").mkdir(parents=True)
    wynik = subprocess.run(
        [BASH, "-c", f'source "{WSPOLNE}"; katalog_pulpitu'],
        env=_srodowisko(dom, PATH=os.environ.get("PATH", "")),
        capture_output=True,
        text=True,
        check=False,
    )
    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout == f"{dom / 'Desktop'}\n"


def test_instalator_zaznacza_wydanie_i_zmiane_wyjscia_jedna_linia_ok() -> None:
    tekst = INSTALUJ.read_text(encoding="utf-8")
    assert 'info "OK: $sha, biezace -> $nazwa"' in tekst
    assert 'nazwa="wydanie-${sha:0:12}"' in tekst
    assert 'exec "$(readlink -f %q)/venv/bin/python" -m %s "$@"' in tekst
