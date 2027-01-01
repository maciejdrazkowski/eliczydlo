"""Kolejność commitów na gałęzi grupy.

Kod modułu i jego przykłady nie idą w jednym commicie. Przed pierwszą zmianą kodu
każdy przykład modułu ma sekcję `[sprawdzenie]`, czyli wynik został potwierdzony,
zanim reguła powstała. Przykład zmieniony po kodzie niesie w opisie commita linię
`Przepis: <eli> <jednostka>`, bo po zmianie kodu przepis trzeba wskazać wprost.

Uruchomienie z katalogu `src/`:
    python scripts/kolejnosc_galezi.py --baza origin/main
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]

_KOD_MODULU = re.compile(r"eliczydlo/moduly/([^/]+)/reguly(?:_[^/]+)?\.py")
_PRZYKLAD = re.compile(r"przyklady/([^/]+)/[^/]+/\d{3}\.toml")
_PLIK_MODULU = re.compile(r"przyklady/([^/]+)/")
_SPRAWDZENIE = re.compile(r"^\[sprawdzenie\]\s*$", re.MULTILINE)
_PRZEPIS = re.compile(r"^Przepis: \S+ \S.*$", re.MULTILINE)


def bledy(baza: str) -> tuple[str, ...]:
    """Naruszenia reguł kolejności w `baza..HEAD`; pusta krotka znaczy zgodność."""
    wynik: list[str] = []
    kod_zmieniony: set[str] = set()
    for sha in _git("rev-list", "--reverse", f"{baza}..HEAD").splitlines():
        rodzic = f"{sha}^"
        pliki = _git("diff-tree", "-r", "--no-commit-id", "--name-only", "--no-renames", "--relative", sha).splitlines()
        kod = {g.group(1) for p in pliki if (g := _KOD_MODULU.fullmatch(p)) is not None}
        przyklady_modulu = {g.group(1) for p in pliki if (g := _PLIK_MODULU.match(p)) is not None}
        przyklady = {g.group(1) for p in pliki if (g := _PRZYKLAD.fullmatch(p)) is not None}
        krotka = sha[:10]
        for modul in sorted(kod & przyklady_modulu):
            wynik.append(f"{krotka}: przykłady i kod modułu {modul} zmieniono w jednym commicie")
        for modul in sorted(kod - kod_zmieniony):
            for plik in _przyklady_modulu(rodzic, modul):
                if not _SPRAWDZENIE.search(_git("show", f"{rodzic}:./{plik}")):
                    wynik.append(
                        f"{krotka}: przed pierwszą zmianą kodu modułu {modul} przykład {plik} nie ma sekcji [sprawdzenie]"
                    )
        po_kodzie = sorted(przyklady & kod_zmieniony)
        if po_kodzie and not _PRZEPIS.search(_git("log", "-1", "--format=%B", sha)):
            wynik.append(
                f"{krotka}: przykłady zmienione po kodzie ({', '.join(po_kodzie)}) bez linii `Przepis: <eli> <jednostka>` w opisie commita"
            )
        kod_zmieniony |= kod
    return tuple(wynik)


def _przyklady_modulu(rev: str, modul: str) -> list[str]:
    """Pliki przykładów modułu w `rev`; `opis.toml` reguły nie jest przykładem."""
    pliki = _git("ls-tree", "-r", "--name-only", rev, "--", f"przyklady/{modul}").splitlines()
    return [p for p in pliki if _PRZYKLAD.fullmatch(p)]


def _git(*argumenty: str) -> str:
    wynik = subprocess.run(
        ["git", *argumenty],
        cwd=SRC,
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return wynik.stdout


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Kolejność commitów na gałęzi grupy.")
    parser.add_argument("--baza", required=True, help="ref, od którego liczy się gałąź, np. origin/main")
    argumenty = parser.parse_args(argv)
    naruszenia = bledy(argumenty.baza)
    for naruszenie in naruszenia:
        print(naruszenie, file=sys.stderr)
    if naruszenia:
        return 1
    print("Kolejność commitów zgodna z regułami.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
