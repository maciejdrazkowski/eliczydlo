"""Bieg grupowy `.github/workflows/grupa.yml`.

Plik czytamy tekstowo, tak jak inne testy workflow w repozytorium. PyYAML nie
należy do zamków, więc składnię YAML sprawdza się przy wczytaniu pliku, a tu
pilnujemy układu zadań, uprawnień i logiki zadania `wynik`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_TEKST = (ROOT / ".github" / "workflows" / "grupa.yml").read_text(encoding="utf-8")
_LINIE = _TEKST.splitlines()

# Zadania, na które `wynik` czeka wprost.
SPRAWDZANE = {"przyklady", "testy", "typy", "operacje", "przegladarka", "okno", "porownanie", "przeniesienie"}
# Lista firm tylko zasila macierz. Gdy padnie, `przeniesienie` jest pominięte i `wynik` czerwienieje.
ZADANIA = SPRAWDZANE | {"firmy-przeniesienia", "wynik"}


def _zadanie(nazwa: str) -> str:
    start = _LINIE.index(f"  {nazwa}:")
    for koniec in range(start + 1, len(_LINIE)):
        linia = _LINIE[koniec]
        if linia and not linia.startswith("   "):
            return "\n".join(_LINIE[start:koniec])
    return "\n".join(_LINIE[start:])


def _identyfikatory_zadan() -> set[str]:
    jobs = _TEKST.index("\njobs:\n")
    return set(re.findall(r"^  ([a-z][a-z0-9-]*):$", _TEKST[jobs:], re.MULTILINE))


def _wywolania_workflow() -> dict[str, str]:
    """Zadanie -> plik z `uses: ./.github/workflows/...` w sekcji `jobs`."""
    wynik: dict[str, str] = {}
    zadanie = ""
    for linia in _LINIE[_LINIE.index("jobs:") :]:
        if dopasowanie := re.fullmatch(r"  ([a-z][a-z0-9-]*):", linia):
            zadanie = dopasowanie.group(1)
        elif dopasowanie := re.fullmatch(r"    uses: \./\.github/workflows/(\S+)", linia):
            wynik[zadanie] = dopasowanie.group(1)
    return wynik


def _blok_on(tekst: str) -> str:
    """Wiersze bloku `on:` pliku workflow, do następnego klucza najwyższego poziomu."""
    linie = tekst.splitlines()
    start = linie.index("on:")
    koniec = next(
        (i for i in range(start + 1, len(linie)) if linie[i] and not linie[i].startswith(" ")),
        len(linie),
    )
    return "\n".join(linie[start:koniec])


def _run_kroku(nazwa: str) -> str:
    """Skrypt z bloku `run: |` kroku o tej nazwie, bez wcięcia bloku."""
    start = _LINIE.index(f"      - name: {nazwa}")
    wejscie = next(i for i in range(start + 1, len(_LINIE)) if _LINIE[i] == "        run: |")
    tresc: list[str] = []
    for linia in _LINIE[wejscie + 1 :]:
        if linia == "" or linia.startswith(" " * 10):
            tresc.append(linia[10:])
        else:
            break
    return "\n".join(tresc) + "\n"


def _wynik_zadan(needs: dict[str, dict[str, str]]) -> int:
    skrypt = _run_kroku("Wynik zadań").replace("python - <<", f"'{sys.executable}' - <<")
    srodowisko = {
        "PATH": os.environ["PATH"],
        "NEEDS": json.dumps(needs),
        "STARY_KOD": "false",
    }
    return subprocess.run(["bash", "-c", skrypt], env=srodowisko, capture_output=True, text=True).returncode


def _zadania(wynik: str = "success") -> dict[str, dict[str, str]]:
    return {nazwa: {"result": wynik} for nazwa in SPRAWDZANE}


def test_wyzwalacz_jest_tylko_reczny() -> None:
    assert "\non:\n  workflow_dispatch:\n" in _TEKST
    assert "push:" not in _TEKST
    assert "tags:" not in _TEKST


def test_tests_yml_wola_grupe_tylko_recznie_i_grupa_go_nie_anuluje() -> None:
    testy = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert testy.splitlines().count("name: Testy") == 1
    zadanie = testy.split("\n  grupa:\n", 1)[1].split("\n\n", 1)[0]
    assert "github.event_name == 'workflow_dispatch'" in zadanie
    assert "uses: ./.github/workflows/grupa.yml" in zadanie
    assert "  workflow_call:" in _blok_on(_TEKST)
    # W wołanym pliku `github.workflow` to nazwa wołającego, więc wspólna grupa anulowałaby cały bieg.
    assert "\n  group: grupa-${{ github.ref }}\n" in _TEKST
    assert 'os.environ.get("GITHUB_WORKFLOW") != "Testy"' in _TEKST


def test_uprawnienia_domyslne_to_odczyt() -> None:
    assert "\npermissions:\n  actions: read\n  contents: read\n" in _TEKST


def test_zadanie_operacje_uruchamia_wejscia_i_los() -> None:
    assert _identyfikatory_zadan() == ZADANIA
    operacje = _zadanie("operacje")
    assert "tests/operacje/test_wejscia.py" in operacje
    assert "python scripts/los_testow.py sprawdz" in operacje


def test_bez_zapisu_do_repozytorium() -> None:
    assert "contents: write" not in _TEKST


def test_zadanie_testy_bierze_zakres_z_zakres_kroku() -> None:
    testy = _zadanie("testy")
    assert "id: zakres" in testy
    assert "TESTY: ${{ steps.zakres.outputs.testy }}" in testy


def test_wynik_czeka_na_wszystkie_zadania_nawet_pominiete() -> None:
    wynik = _zadanie("wynik")
    assert "if: ${{ always() }}" in wynik
    wymienione = set(re.findall(r"^      - ([a-z][a-z0-9-]*)$", wynik, re.MULTILINE))
    assert wymienione == SPRAWDZANE


def test_zadanie_wolajace_workflow_ma_workflow_call() -> None:
    wywolania = _wywolania_workflow()
    assert "okno" in wywolania
    for zadanie, plik in wywolania.items():
        sciezka = ROOT / ".github" / "workflows" / plik
        assert sciezka.is_file(), f"{zadanie}: brak {plik}"
        assert "  workflow_call:" in _blok_on(sciezka.read_text(encoding="utf-8")), f"{zadanie}: {plik} bez workflow_call"


def test_zadania_z_kodem_pobieraja_historie_do_zakresu() -> None:
    for nazwa in ("przyklady", "testy", "wynik"):
        assert "fetch-depth: 0" in _zadanie(nazwa)


def test_wszystkie_zadania_zielone_daja_zielony_wynik() -> None:
    assert _wynik_zadan(_zadania()) == 0


def test_pominiety_job_daje_czerwony_wynik() -> None:
    needs = _zadania()
    del needs["testy"]
    assert _wynik_zadan(needs) == 1


def test_pominiete_okno_daje_czerwony_wynik() -> None:
    assert _wynik_zadan(_zadania("skipped")) == 1


def test_nieudany_job_daje_czerwony_wynik() -> None:
    needs = _zadania()
    needs["typy"] = {"result": "failure"}
    assert _wynik_zadan(needs) == 1
