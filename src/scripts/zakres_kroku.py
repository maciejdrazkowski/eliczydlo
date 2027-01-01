"""Zakres grupowego biegu: które moduły sprawdzić i czy zmienił się stary kod.

Bieg `.github/workflows/grupa.yml` wylicza zakres z listy zmienionych ścieżek.
Zmiana w `moduly/<m>/`, `przyklady/<m>/` albo `tests/moduly/<m>/` daje moduł `<m>`
i moduły, które go importują, bo ich przykłady liczą się na jego kodzie.
Zmiana nowego kodu spoza modułów, plik spoza tych katalogów i ścieżka
nierozpoznana dają wszystkie moduły. Zmiana starego kodu albo starego testu
ustawia `stary_kod`, bo wtedy wymagany jest zielony `tests.yml` na tym commicie.

Uruchomienie z katalogu `src/`:
    python scripts/zakres_kroku.py --baza origin/main
wypisuje linie `moduly=...`, `testy=...` i `stary_kod=...`, więc wynik idzie wprost do
`$GITHUB_OUTPUT`.
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SRC = Path(__file__).resolve().parents[1]
# `tests/` nie jest zainstalowanym pakietem, więc katalog `src/` trafia na ścieżkę
# importu tak samo jak w `scripts/zrzuty_gui_zdalne.py`.
sys.path.insert(0, str(SRC))

from tests.uklad import NOWE_KATALOGI, NOWE_PLIKI, czy_nowy  # noqa: E402

PAKIET = SRC / "eliczydlo"

# Nowy kod pod `eliczydlo/`. Moduły opierają się na tych katalogach, więc zmiana
# w nich dotyka wszystkich modułów. Pozostałe pliki pakietu to stary kod.
NOWY_KOD = frozenset(
    {
        "silnik",
        "przepisy",
        "moduly",
        "operacje",
        "przeniesienie",
        "okno",
        "strona",
        "sekrety",
        "stan_firmy.py",
        "wejscie_cli.py",
    }
)


@dataclass(frozen=True, slots=True)
class Zakres:
    moduly: tuple[str, ...]
    stary_kod: bool


def zakres(zmienione: tuple[str, ...]) -> Zakres:
    """Moduły do sprawdzenia i flaga starego kodu dla ścieżek względem `src/`."""
    wszystkie = _moduly_pakietu()
    wybrane: set[str] = set()
    zmiana_calego_kodu = False
    stary_kod = False
    for sciezka in zmienione:
        czesci = PurePosixPath(sciezka).parts
        if not czesci:
            continue
        if czesci[0] == "tests":
            if not czy_nowy(SRC / sciezka):
                stary_kod = True
            elif len(czesci) > 2 and czesci[1] == "moduly" and "." not in czesci[2]:
                wybrane.add(czesci[2])
        elif czesci[0] == "przyklady" and len(czesci) > 2:
            wybrane.add(czesci[1])
        else:
            w_pakiecie = czesci[0] == "eliczydlo"
            rel = czesci[1:] if w_pakiecie else czesci
            if rel[:1] == ("moduly",) and len(rel) > 2:
                wybrane.add(rel[1])
            elif w_pakiecie and rel and rel[0] not in NOWY_KOD:
                stary_kod = True
            else:
                zmiana_calego_kodu = True
    if zmiana_calego_kodu:
        wybrane |= wszystkie
    moduly = _z_zaleznymi(wybrane, _importujacy(_katalogi_modulow()))
    return Zakres(moduly=moduly, stary_kod=stary_kod)


def sciezki_testow(moduly: tuple[str, ...]) -> tuple[str, ...]:
    """Katalogi i pliki testów z `tests/uklad.py` w biegu grupowym, względem `src/`.

    Pełne testy modułu biegną tylko dla zmienionych modułów, więc z katalogu `moduly`
    wchodzą katalogi podanych modułów, a nie cały katalog. Pliki testów leżące wprost
    w `moduly` nie należą do żadnego katalogu modułu, więc wchodzą zawsze."""
    wynik = [f"tests/{katalog}" for katalog in NOWE_KATALOGI if katalog != "moduly"]
    wynik += [f"tests/moduly/{modul}" for modul in moduly]
    wynik += [f"tests/moduly/{plik.name}" for plik in sorted((SRC / "tests" / "moduly").glob("test_*.py"))]
    wynik += [f"tests/{plik}" for plik in NOWE_PLIKI]
    return tuple(wynik)


def zmienione(baza: str) -> tuple[str, ...]:
    """Ścieżki zmienione od `baza` do HEAD, względem `src/`."""
    wynik = subprocess.run(
        ["git", "diff", "--relative", "--no-renames", "--name-only", f"{baza}...HEAD"],
        cwd=SRC,
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return tuple(linia for linia in wynik.stdout.splitlines() if linia)


def _moduly_pakietu() -> frozenset[str]:
    """Moduły to katalogi z regułami; szkic bez `reguly*.py` nie wchodzi do biegu."""
    return frozenset(m for m in _katalogi_modulow() if any((PAKIET / "moduly" / m).glob("reguly*.py")))


def _katalogi_modulow() -> frozenset[str]:
    """Każdy katalog pod `moduly/`, także bez reguł: moduł bez `reguly*.py` też może być importowany."""
    katalog = PAKIET / "moduly"
    if not katalog.is_dir():
        return frozenset()
    return frozenset(p.name for p in katalog.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def _importujacy(moduly: frozenset[str]) -> dict[str, set[str]]:
    """Dla każdego modułu zbiór modułów, które go importują wprost."""
    wynik: dict[str, set[str]] = {}
    for autor in moduly:
        for plik in (PAKIET / "moduly" / autor).rglob("*.py"):
            drzewo = ast.parse(plik.read_text(encoding="utf-8"), filename=str(plik))
            for cel in _importowane_moduly(drzewo):
                if cel in moduly and cel != autor:
                    wynik.setdefault(cel, set()).add(autor)
    return wynik


def _importowane_moduly(drzewo: ast.AST) -> set[str]:
    """Nazwy modułów z importów `moduly.<m>` albo `eliczydlo.moduly.<m>`."""
    cele: set[str] = set()
    for wezel in ast.walk(drzewo):
        nazwy: list[str] = []
        if isinstance(wezel, ast.Import):
            nazwy = [alias.name for alias in wezel.names]
        elif isinstance(wezel, ast.ImportFrom) and wezel.module is not None:
            nazwy = [wezel.module]
            if wezel.module in ("moduly", "eliczydlo.moduly"):
                nazwy += [f"moduly.{alias.name}" for alias in wezel.names]
        for nazwa in nazwy:
            czesci = nazwa.split(".")
            if czesci[0] == "eliczydlo":
                czesci = czesci[1:]
            if len(czesci) >= 2 and czesci[0] == "moduly":
                cele.add(czesci[1])
    return cele


def _z_zaleznymi(poczatkowe: set[str], importujacy: dict[str, set[str]]) -> tuple[str, ...]:
    """Zmienione moduły razem z tymi, które importują je pośrednio."""
    wynik = set(poczatkowe)
    do_sprawdzenia = list(poczatkowe)
    while do_sprawdzenia:
        modul = do_sprawdzenia.pop()
        for autor in importujacy.get(modul, set()):
            if autor not in wynik:
                wynik.add(autor)
                do_sprawdzenia.append(autor)
    return tuple(sorted(wynik))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Moduły i stary kod dla grupowego biegu.")
    parser.add_argument("--baza", required=True, help="ref, od którego liczy się zmiany, np. origin/main")
    argumenty = parser.parse_args(argv)
    wynik = zakres(zmienione(argumenty.baza))
    print(f"moduly={' '.join(wynik.moduly)}")
    print(f"testy={' '.join(sciezki_testow(wynik.moduly))}")
    print(f"stary_kod={'true' if wynik.stary_kod else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
