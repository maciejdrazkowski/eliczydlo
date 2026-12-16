"""Opis wydania GitHub: sekcja wersji z CHANGELOG.md i commit tagu.

Wszystkie workflow wydania (instalator Windows, instalator Linux, instalacja serwera) biorą opis z tego
samego miejsca, więc opis wydania nie rozjeżdża się z historią zmian:

    python3 src/scripts/notka_wydania.py --tag v0.2.0 --sha <sha commita tagu>

Na wyjściu jest treść sekcji `## 0.2.0 ...` (od pierwszej linii po nagłówku do następnego `## `), a na końcu
stopka z tagiem i SHA. Nagłówek sekcji nie wchodzi do opisu, bo tytuł wydania niesie już numer wersji.

Odmowa (kod 1, komunikat na stderr) przy tagu bez formy `vX.Y.Z`, SHA innym niż 40 znaków szesnastkowych,
braku sekcji wersji albo sekcji bez treści. Pusty opis wydania byłby cichą porażką.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCIEZKA_CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"

_TAG = re.compile(r"^v(?P<wersja>\d+\.\d+\.\d+)$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


class BladNotki(Exception):
    """Notki nie da się zbudować z tych danych."""


def wersja_z_tagu(tag: str) -> str:
    dopasowanie = _TAG.match(tag)
    if dopasowanie is None:
        raise BladNotki(f"tag {tag!r} nie ma formy vX.Y.Z")
    return dopasowanie.group("wersja")


def wyciagnij_sekcje(changelog: str, wersja: str) -> str:
    """Treść sekcji `## <wersja>` bez nagłówka, przycięta z pustych linii na brzegach."""
    linie = changelog.splitlines()
    poczatek = None
    for numer, linia in enumerate(linie):
        if linia == f"## {wersja}" or linia.startswith(f"## {wersja} "):
            poczatek = numer + 1
            break
    if poczatek is None:
        raise BladNotki(f"w CHANGELOG nie ma sekcji ## {wersja}")
    koniec = len(linie)
    for numer in range(poczatek, len(linie)):
        if linie[numer].startswith("## "):
            koniec = numer
            break
    tresc = "\n".join(linie[poczatek:koniec]).strip("\n")
    if not tresc.strip():
        raise BladNotki(f"sekcja ## {wersja} w CHANGELOG jest pusta")
    return tresc


def zloz_notke(changelog: str, tag: str, sha: str) -> str:
    if _SHA.match(sha) is None:
        raise BladNotki(f"SHA {sha!r} to nie 40 znaków szesnastkowych")
    wersja = wersja_z_tagu(tag)
    tresc = wyciagnij_sekcje(changelog, wersja)
    stopka = (
        f"Kod wydania: commit `{sha}` (tag `{tag}`). Instalator Windows, paczka Linux "
        f"i serwer z `git checkout {tag}` pochodzą z tego commita."
    )
    return f"{tresc}\n\n---\n\n{stopka}\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Opis wydania GitHub z sekcji CHANGELOG.md.")
    parser.add_argument("--tag", required=True, help="tag wydania, np. v0.2.0")
    parser.add_argument("--sha", required=True, help="SHA commita tagu")
    parser.add_argument("--changelog", type=Path, default=SCIEZKA_CHANGELOG, help="plik CHANGELOG.md")
    argumenty = parser.parse_args(argv)
    try:
        notka = zloz_notke(argumenty.changelog.read_text(encoding="utf-8"), argumenty.tag, argumenty.sha)
    except BladNotki as blad:
        print(f"notka_wydania.py: {blad}", file=sys.stderr)
        return 1
    sys.stdout.write(notka)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
