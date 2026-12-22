"""Manifest wydania — co NAPRAWDĘ jest w zbudowanym kole, nie co deklaruje
`pyproject.toml`.

    cd src && ./.venv/Scripts/python.exe scripts/sprawdz_manifest_wydania.py

Kod wyjścia: `0`, gdy zbiór plików nie-kodowych na dysku (wewnątrz pakietu
`eliczydlo`) pokrywa się dokładnie ze zbiorem takich plików w zbudowanym
kole. Inaczej `1`.

Domyślnie skrypt buduje koło sam (`pip wheel --no-deps`) do katalogu
tymczasowego i sprawdza na nim. Można też podać ścieżkę do koła już
zbudowanego gdzie indziej — pierwszy argument wiersza poleceń.

## Po co to w ogóle jest

`[tool.setuptools.package-data]` w `pyproject.toml` może być poprawne co do
składni i nadal nie odpowiadać rzeczywistości — deklaracja i artefakt to
dwa różne byty. Dokładnie to zdarzyło się zadaniu: wpis wyglądał
dobrze, a pliki `.xsd` i tak nie wchodziły do koła, bo leżały POZA
katalogiem pakietu (`src/tests/xsd/`, nie `src/eliczydlo/...`) — czytanie
samego `pyproject.toml` nigdy by tego nie pokazało. Koło jest zwykłym ZIP-em;
`zipfile.ZipFile.namelist` rozstrzyga to pytanie w jednej linijce, bez
zgadywania po treści konfiguracji.

## Dlaczego bez wzorców w domenie sprawdzenia

Strona „co jest na dysku" NIE filtruje po rozszerzeniu (`*.sql`, `*.xsd`,
`*.qss`, ...) — bierze WSZYSTKO, co nie jest kodem (`.py`) i nie jest
artefaktem bajtkodu (`__pycache__/`, `.pyc`, `.pyo`). Wzorzec typu
`00*.sql` wygląda na działający dokładnie do chwili, w której dochodzi plik
o innym prefiksie (np. dwucyfrowy numer migracji zamienia się na
czterocyfrowy) — i wtedy milcząco przestaje widzieć nowy plik, zamiast o
nim powiedzieć. Domena „wszystko poza kodem i bajtkodem" nie ma tego
problemu: nowy typ pliku (nowe rozszerzenie, nowy podkatalog) trafia do
sprawdzenia automatycznie, bez zmiany tego skryptu.

Jeśli kiedyś pojawi się plik na dysku, który ŚWIADOMIE nie ma prawa trafić
do koła, wyjątek dopisuje się tutaj po jednej, dosłownej ścieżce
(`WYKLUCZENIA_JAWNE`) — nigdy jako wzorzec, z tego samego powodu co wyżej.

Dziś lista ma piętnaście wpisów: czternaście `README.md` modułów pakietu
i `web/static/README.md`. Rozstrzygnięcie i uzasadnienie stoi w `pyproject.toml`,
przy `[tool.setuptools.package-data]`; ten skrypt tylko odzwierciedla tę samą
decyzję, żeby manifest nie kłamał czerwonym wynikiem o czymś, co jest już
rozstrzygnięte świadomie. `core/schematy_xsd/README.md` jest jedynym, który
wchodzi do koła.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

#: `src/scripts/` w górę o jeden poziom.
KATALOG_SRC = Path(__file__).resolve().parents[1]

#: Katalog pakietu, którego zawartość na dysku jest tu badana.
NAZWA_PAKIETU = "eliczydlo"
KATALOG_PAKIETU = KATALOG_SRC / NAZWA_PAKIETU

#: Rozszerzenia bajtkodu/artefaktów kompilacji — nigdy nie są zamierzoną
#: treścią koła, więc wykluczone kategorycznie (nie jako wzorzec treści,
#: tylko jako kategoria: to, co Python sam dopisuje przy uruchomieniu).
ROZSZERZENIA_BAJTKODU = {".pyc", ".pyo", ".pyd"}

#: Katalogi, których zawartość nigdy nie jest źródłem paczki (bajtkod).
KATALOGI_WYKLUCZONE = {"__pycache__"}

#: Pliki na dysku, które ŚWIADOMIE nie mają prawa trafić do koła — po jednej
#: dosłownej ścieżce względem `KATALOG_SRC` (czyli z prefiksem
#: `eliczydlo/`), nigdy jako wzorzec (patrz docstring modułu). Uzasadnienie
#: każdego wpisu: `pyproject.toml`, `[tool.setuptools.package-data]`
# czternaście notatek architektonicznych dla programisty, bez
#: czytelnika w zainstalowanym programie, i `web/static/README.md`.
#: `core/schematy_xsd/README.md` NIE jest tu wypisany, bo naprawdę wchodzi
#: do koła, bo to jedyny README, który dokumentuje czynność właściciela
#: (podstawienie nowszego schematu MF), nie tylko architekturę kodu.
WYKLUCZENIA_JAWNE: set[str] = {
    "eliczydlo/bank/README.md",
    "eliczydlo/core/README.md",
    "eliczydlo/faktury/README.md",
    "eliczydlo/gui/README.md",
    "eliczydlo/jpk/README.md",
    "eliczydlo/kpir/README.md",
    "eliczydlo/ksef/README.md",
    "eliczydlo/ksiegi/README.md",
    "eliczydlo/place/README.md",
    "eliczydlo/podatki/README.md",
    "eliczydlo/rejestr_vat/README.md",
    "eliczydlo/terminarz/README.md",
    "eliczydlo/vat_ue/README.md",
    "eliczydlo/zus/README.md",
    # c strony: pochodzenie i skrót SHA-256 kopii htmx (dla dewelopera
    # aktualizującego plik), nie plik strony — patrz `pyproject.toml`,
    # wpisy `web/…` w `[tool.setuptools.package-data]`.
    "eliczydlo/web/static/README.md",
}


def pliki_niekodowe_na_dysku(katalog_pakietu: Path) -> set[str]:
    """Ścieżki (`eliczydlo/...`, `/` niezależnie od platformy) wszystkich
    plików nie-kodowych leżących na dysku wewnątrz pakietu."""
    znalezione: set[str] = set()
    for sciezka in katalog_pakietu.rglob("*"):
        if not sciezka.is_file():
            continue
        if KATALOGI_WYKLUCZONE & set(sciezka.relative_to(katalog_pakietu).parts[:-1]):
            continue
        if sciezka.suffix.lower() in {".py", *ROZSZERZENIA_BAJTKODU}:
            continue
        wzgledna = sciezka.relative_to(katalog_pakietu.parent).as_posix()
        if wzgledna in WYKLUCZENIA_JAWNE:
            continue
        znalezione.add(wzgledna)
    return znalezione


def zbuduj_kolo(katalog_zrodel: Path, katalog_wyjsciowy: Path) -> Path:
    """`pip wheel --no-deps` katalogu `katalog_zrodel` do `katalog_wyjsciowy`.

    Zwraca ścieżkę zbudowanego pliku `.whl`. Rzuca `RuntimeError` z pełnym
    wyjściem `pip`, gdy budowa się nie powiedzie — bez tego przyczyna
    awarii budowy ginęłaby w kodzie wyjścia `subprocess.run`."""
    wynik = subprocess.run(
        [
            sys.executable, "-m", "pip", "wheel", "--no-deps",
            "-w", str(katalog_wyjsciowy), str(katalog_zrodel),
        ],
        capture_output=True,
        text=True,
    )
    if wynik.returncode != 0:
        raise RuntimeError(
            f"Budowa koła nie powiodła się (kod {wynik.returncode}).\n"
            f"--- stdout ---\n{wynik.stdout}\n--- stderr ---\n{wynik.stderr}"
        )
    kola = sorted(katalog_wyjsciowy.glob("*.whl"))
    if not kola:
        raise RuntimeError(
            f"pip wheel zakończył się kodem 0, ale nie zostawił pliku .whl w {katalog_wyjsciowy}."
        )
    return kola[-1]


def pliki_niekodowe_w_kole(sciezka_kola: Path) -> set[str]:
    """Ścieżki wszystkich plików nie-kodowych pakietu `eliczydlo` w
    zbudowanym kole — prosty odczyt ZIP-a, bez odwołania do konfiguracji."""
    with zipfile.ZipFile(sciezka_kola) as archiwum:
        nazwy = archiwum.namelist()
    return {
        nazwa
        for nazwa in nazwy
        if nazwa.startswith(f"{NAZWA_PAKIETU}/")
        and not nazwa.endswith("/")
        and not nazwa.endswith(".py")
        and ".dist-info/" not in nazwa
        and "__pycache__" not in nazwa
    }


def sprawdz(sciezka_kola: Path) -> tuple[set[str], set[str], set[str]]:
    """Zwraca `(na_dysku, brakujace_w_kole, nadmiarowe_w_kole)`."""
    na_dysku = pliki_niekodowe_na_dysku(KATALOG_PAKIETU)
    w_kole = pliki_niekodowe_w_kole(sciezka_kola)
    return na_dysku, na_dysku - w_kole, w_kole - na_dysku


def _wedlug_rozszerzenia(sciezki: set[str]) -> dict[str, int]:
    liczniki: dict[str, int] = {}
    for sciezka in sciezki:
        rozszerzenie = Path(sciezka).suffix.lower() or "(bez rozszerzenia)"
        liczniki[rozszerzenie] = liczniki.get(rozszerzenie, 0) + 1
    return liczniki


def uruchom(argumenty: list[str]) -> int:
    """Drukuje wynik sprawdzenia i zwraca kod wyjścia procesu."""
    katalog_tymczasowy: tempfile.TemporaryDirectory[str] | None = None
    try:
        if argumenty:
            sciezka_kola = Path(argumenty[0]).resolve()
            if not sciezka_kola.is_file():
                print(f"BŁĄD: nie znaleziono podanego koła: {sciezka_kola}")
                return 1
            print(f"=== manifest wydania: koło podane w wierszu poleceń ({sciezka_kola.name}) ===")
        else:
            katalog_tymczasowy = tempfile.TemporaryDirectory(prefix="manifest-wydania-")
            print(f"=== manifest wydania: budowanie koła z {KATALOG_SRC} ===")
            sciezka_kola = zbuduj_kolo(KATALOG_SRC, Path(katalog_tymczasowy.name))
            print(f"    zbudowano: {sciezka_kola.name}")

        na_dysku, brakujace, nadmiarowe = sprawdz(sciezka_kola)

        print(f"\nPlików nie-kodowych na dysku: {len(na_dysku)}")
        for rozszerzenie, liczba in sorted(_wedlug_rozszerzenia(na_dysku).items()):
            print(f"    {rozszerzenie}: {liczba}")

        if not brakujace and not nadmiarowe:
            print("\nOK — koło zawiera dokładnie te pliki nie-kodowe, co dysk.")
            return 0

        if brakujace:
            print(
                f"\nBRAK W KOLE — {len(brakujace)} plik(ów) jest na dysku, "
                "a koło ich nie zawiera:"
            )
            for sciezka in sorted(brakujace):
                print(f"    {sciezka}")

        if nadmiarowe:
            print(
                f"\nNADMIAR W KOLE — {len(nadmiarowe)} plik(ów) jest w kole, "
                "a na dysku ich nie ma:"
            )
            for sciezka in sorted(nadmiarowe):
                print(f"    {sciezka}")

        print("\nManifest NIE trzyma. Patrz docstring modułu — poprawka należy do "
              "[tool.setuptools.package-data] w pyproject.toml, nie do tego skryptu.")
        return 1
    finally:
        if katalog_tymczasowy is not None:
            katalog_tymczasowy.cleanup()


if __name__ == "__main__":
    raise SystemExit(uruchom(sys.argv[1:]))
