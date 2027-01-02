"""Bieg grupowy `.github/workflows/grupa.yml`.

Plik czytamy tekstowo, tak jak inne testy workflow w repozytorium. PyYAML nie
należy do zamków, więc składnię YAML sprawdza się przy wczytaniu pliku, a tu
pilnujemy układu zadań, uprawnień i logiki zadania `wynik`.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import WARSZAWA
from porownanie.firmy import wczytaj as wczytaj_firme

ROOT = Path(__file__).resolve().parents[2]
SKRYPT = ROOT / "src" / "scripts" / "przeniesienie_grupy.py"
_TEKST = (ROOT / ".github" / "workflows" / "grupa.yml").read_text(encoding="utf-8")
_LINIE = _TEKST.splitlines()

# Zadania, na które `wynik` czeka wprost.
SPRAWDZANE = {"przyklady", "testy", "typy", "operacje", "przegladarka", "okno", "porownanie", "przeniesienie"}
# Lista firm tylko zasila macierz. Gdy padnie, `przeniesienie` jest pominięte i `wynik` czerwienieje.
# Instalator Windows biegnie w jednym z dwóch zadań zależnie od typu ref, drugie jest pominięte.
INSTALATORY = {"instalator-windows", "instalator-windows-publikacja", "instalator-linux", "instalator-linux-publikacja"}
ZADANIA = SPRAWDZANE | INSTALATORY | {"firmy-przeniesienia", "wynik"}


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


def _uruchom_wynik(needs: dict[str, dict[str, str]], srodowisko: dict[str, str]) -> subprocess.CompletedProcess[str]:
    skrypt = _run_kroku("Wynik zadań").replace("python - <<", f"'{sys.executable}' - <<")
    return subprocess.run(
        ["bash", "-c", skrypt],
        env={"NEEDS": json.dumps(needs), **srodowisko},
        capture_output=True,
        text=True,
        check=False,
    )


def _wynik_zadan(needs: dict[str, dict[str, str]]) -> int:
    return _uruchom_wynik(needs, {"PATH": os.environ["PATH"], "STARY_KOD": "false"}).returncode


def _zadania(wynik: str = "success") -> dict[str, dict[str, str]]:
    zadania = {nazwa: {"result": wynik} for nazwa in SPRAWDZANE}
    # Na gałęzi biegną zadania `instalator-*`, a publikacje z tagu są pominięte.
    for nazwa in INSTALATORY:
        zadania[nazwa] = {"result": "skipped" if nazwa.endswith("-publikacja") else wynik}
    return zadania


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


def _zadania_z_zapisem() -> set[str]:
    zadania: set[str] = set()
    biezace = ""
    for linia in _LINIE[_LINIE.index("jobs:") :]:
        if dopasowanie := re.fullmatch(r"  ([a-z][a-z0-9-]*):", linia):
            biezace = dopasowanie.group(1)
        elif linia.strip() == "contents: write":
            zadania.add(biezace)
    return zadania


def test_bez_zapisu_do_repozytorium_poza_publikacja() -> None:
    # Zapis do wydania ma tylko publikacja z tagu; reszta biegu czyta repozytorium.
    zapis = _zadania_z_zapisem()
    assert zapis
    assert all(zadanie.endswith("-publikacja") for zadanie in zapis)


def test_tag_publikuje_instalatory_i_pomija_zadania_z_galezi() -> None:
    srodowisko = {"PATH": os.environ["PATH"], "STARY_KOD": "false", "GITHUB_REF_TYPE": "tag"}
    zadania = _zadania()
    for nazwa in INSTALATORY:
        zadania[nazwa] = {"result": "success" if nazwa.endswith("-publikacja") else "skipped"}
    assert _uruchom_wynik(zadania, srodowisko).returncode == 0
    # Publikacja, która została pominięta, czerwieni wynik.
    zadania["instalator-windows-publikacja"] = {"result": "skipped"}
    assert _uruchom_wynik(zadania, srodowisko).returncode == 1


def test_zadanie_testy_bierze_zakres_z_zakres_kroku() -> None:
    testy = _zadanie("testy")
    assert "id: zakres" in testy
    assert "TESTY: ${{ steps.zakres.outputs.testy }}" in testy


def test_wynik_czeka_na_wszystkie_zadania_nawet_pominiete() -> None:
    wynik = _zadanie("wynik")
    assert "if: ${{ always() }}" in wynik
    wymienione = set(re.findall(r"^      - ([a-z][a-z0-9-]*)$", wynik, re.MULTILINE))
    assert wymienione == SPRAWDZANE | INSTALATORY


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


def _bramka_starego_kodu(
    tmp_path: Path, wynik_gh: str, *, stary_kod: str = "true", przebieg: str = "Grupa"
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Krok `Wynik zadań` z fikcyjnym `gh` na PATH. Zwraca wynik i dziennik wywołań `gh`."""
    katalog = tmp_path / "bin"
    katalog.mkdir()
    dziennik = tmp_path / "gh.log"
    gh = katalog / "gh"
    gh.write_text(f'#!/bin/bash\necho "$@" >> "{dziennik}"\necho "{wynik_gh}"\n', encoding="utf-8")
    gh.chmod(0o755)
    srodowisko = {
        "PATH": f"{katalog}{os.pathsep}{os.environ['PATH']}",
        "STARY_KOD": stary_kod,
        "GITHUB_REPOSITORY": "przyklad/eliczydlo",
        "GITHUB_SHA": "0" * 40,
        "GITHUB_WORKFLOW": przebieg,
    }
    return _uruchom_wynik(_zadania(), srodowisko), dziennik


def test_bramka_zielony_tests_yml_daje_zero(tmp_path: Path) -> None:
    wynik, dziennik = _bramka_starego_kodu(tmp_path, "success")
    assert wynik.returncode == 0, wynik.stdout + wynik.stderr
    assert "repos/przyklad/eliczydlo/actions/workflows/tests.yml/runs?head_sha=" in dziennik.read_text(encoding="utf-8")


def test_bramka_nieudany_tests_yml_daje_jeden(tmp_path: Path) -> None:
    wynik, _ = _bramka_starego_kodu(tmp_path, "failure")
    assert wynik.returncode == 1
    assert "tests.yml na tym commicie: failure, oczekiwano success" in wynik.stdout


def test_bramka_brak_biegu_tests_yml_daje_jeden(tmp_path: Path) -> None:
    wynik, _ = _bramka_starego_kodu(tmp_path, "brak")
    assert wynik.returncode == 1
    assert "tests.yml na tym commicie: brak, oczekiwano success" in wynik.stdout


def test_bramka_przy_biegu_z_testow_nie_wola_gh(tmp_path: Path) -> None:
    wynik, dziennik = _bramka_starego_kodu(tmp_path, "failure", przebieg="Testy")
    assert wynik.returncode == 0, wynik.stdout + wynik.stderr
    assert not dziennik.exists()


def test_bramka_bez_zmiany_starego_kodu_nie_wola_gh(tmp_path: Path) -> None:
    wynik, dziennik = _bramka_starego_kodu(tmp_path, "failure", stary_kod="false")
    assert wynik.returncode == 0, wynik.stdout + wynik.stderr
    assert not dziennik.exists()


def test_przeniesienie_wola_skrypt_zamiast_heredocow() -> None:
    przeniesienie = _zadanie("przeniesienie")
    assert "<<'PY'" not in przeniesienie
    assert 'scripts/przeniesienie_grupy.py zbuduj --firma "$FIRMA" --tryb pelna' in przeniesienie
    assert (
        'scripts/przeniesienie_grupy.py zbuduj --firma "$FIRMA" --tryb czesciowa --moduly "$MODULY_CZESCIOWE"'
        in przeniesienie
    )
    assert 'scripts/przeniesienie_grupy.py przelacz --firma "$FIRMA"' in przeniesienie
    # Nazwy kroków i identyfikatory, z których biorą się wyjścia, zostają jak były.
    assert "      - name: Zbudowanie bazy, dowód i kontrola negatywna\n" in przeniesienie
    assert "        id: zbuduj\n" in przeniesienie
    assert "        id: czesciowa\n" in przeniesienie
    assert "if: ${{ steps.zbuduj.outputs.kompletna == 'true' }}" in przeniesienie


def test_przegladarka_uruchamia_nowe_pliki_przegladarki() -> None:
    przegladarka = _zadanie("przegladarka")
    for plik in (
        "test_przegladarka_klawisze.py",
        "test_przegladarka_uklad_pol.py",
        "test_przegladarka_schowek_most.py",
        "test_przegladarka_klucz_dostepu.py",
    ):
        assert f"tests/strona/{plik}" in przegladarka
    # Pominięte testy czerwienią zadanie, bo bez Chromium nic nie zostaje dowiedzione.
    assert 'pominiete == 0' in przegladarka


def _zaladuj_skrypt() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("przeniesienie_grupy", SKRYPT)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    # Dataclass z `from __future__ import annotations` szuka modułu w `sys.modules`.
    sys.modules[specyfikacja.name] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


def test_moduly_gotowe_ida_z_podmienionej_listy(monkeypatch: pytest.MonkeyPatch) -> None:
    skrypt = _zaladuj_skrypt()
    ff = wczytaj_firme(ROOT / "src" / "porownanie" / "firmy", "F01")
    monkeypatch.setattr(gotowosc, "GOTOWE", ())
    assert skrypt.gotowe_moduly(ff) == ()
    wpis = SimpleNamespace(modul="pcc", gdy=SimpleNamespace(pasuje=lambda cechy: True))
    monkeypatch.setattr(gotowosc, "GOTOWE", (wpis,))
    assert skrypt.gotowe_moduly(ff) == ("pcc",)


def _nowa_baza(tmp_path: Path, *, z_czynnoscia: bool) -> Path:
    nowa = tmp_path / "nowa.sqlite"
    with closing(otworz(nowa)) as polaczenie:
        migruj(polaczenie, teraz=datetime(2027, 1, 5, 9, tzinfo=WARSZAWA))
        if z_czynnoscia:
            polaczenie.execute(
                "INSERT INTO czynnosc_cywilnoprawna (rodzaj, dzien, wartosc_gr, utworzono) "
                "VALUES ('zakup_rzeczy', '2027-01-05', 10000, '2027-01-05T09:00:00+01:00')"
            )
    return nowa


def test_blokada_cofniecia_dopisuje_wpis_pcc(tmp_path: Path) -> None:
    skrypt = _zaladuj_skrypt()
    nowa = _nowa_baza(tmp_path, z_czynnoscia=True)
    assert skrypt._czynnosc_bez_blokady(nowa) == 1
    with closing(sqlite3.connect(nowa)) as polaczenie:
        skrypt._wpis_blokady(polaczenie, 1)
        polaczenie.commit()
    with closing(sqlite3.connect(nowa)) as polaczenie:
        wiersze = polaczenie.execute(
            "SELECT id, cofa_id, powod_cofniecia, obliczenie_id, wartosc_gr FROM czynnosc_cywilnoprawna ORDER BY id"
        ).fetchall()
    # Wiersz z danymi zostaje bez zmian. Blokadę niesie nowy wiersz z `cofa_id`, czyli warunek z `opisy/pcc.toml`.
    assert wiersze[0] == (1, None, None, None, 10000)
    assert wiersze[1][:2] == (2, 1)
    assert wiersze[1][2]
    assert wiersze[1][3:] == (None, 10000)
    assert skrypt._czynnosc_bez_blokady(nowa) is None


def test_firma_bez_danych_pcc_nie_ma_wiersza_do_blokady(tmp_path: Path) -> None:
    skrypt = _zaladuj_skrypt()
    assert skrypt._czynnosc_bez_blokady(_nowa_baza(tmp_path, z_czynnoscia=False)) is None
