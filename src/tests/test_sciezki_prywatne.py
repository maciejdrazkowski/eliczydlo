"""Kod repozytorium nie zawiera ścieżki prywatnego katalogu właściciela.

Skrypty dostają katalogi z zewnątrz: zmienną środowiskową albo argumentem. Wzorzec `/root/<nazwa>`
łapie ścieżkę w kodzie, w komentarzu i w tekście pliku innego niż Python. Przykład w opisie
(docstring, wartość `help=`) jest dozwolony.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1]
KATALOGI = ("scripts", "eliczydlo", "przyklady", "porownanie")
PRYWATNA = re.compile(r"(?<![\w.])/root/[\w.~-]+")
#: Argumenty, których wartość to opis dla człowieka, a nie ścieżka, której używa kod.
OPISY = frozenset({"help", "description", "epilog"})


def _pliki() -> list[Path]:
    return sorted(
        p for katalog in KATALOGI for p in (SRC / katalog).rglob("*") if p.is_file() and "__pycache__" not in p.parts
    )


def _opisy(drzewo: ast.AST) -> set[ast.AST]:
    """Węzły tekstów będących opisem: docstring modułu, klasy albo funkcji i wartości `OPISY`."""
    wynik: set[ast.AST] = set()
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and wezel.body:
            pierwsza = wezel.body[0]
            if isinstance(pierwsza, ast.Expr):
                wynik.add(pierwsza.value)
        if isinstance(wezel, ast.keyword) and wezel.arg in OPISY:
            wynik.add(wezel.value)
    return wynik


def _naruszenia(plik: Path) -> list[str]:
    """Miejsca z prywatną ścieżką w pliku. Pliki, które nie są tekstem UTF-8, pomija."""
    try:
        tekst = plik.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    if plik.suffix != ".py":
        return [f"{nr}: {linia.strip()}" for nr, linia in enumerate(tekst.splitlines(), 1) if PRYWATNA.search(linia)]
    drzewo = ast.parse(tekst)
    opisy = _opisy(drzewo)
    wynik = [
        f"{wezel.lineno}: {wezel.value}"
        for wezel in ast.walk(drzewo)
        if isinstance(wezel, ast.Constant)
        and isinstance(wezel.value, str)
        and wezel not in opisy
        and PRYWATNA.search(wezel.value)
    ]
    for token in tokenize.generate_tokens(io.StringIO(tekst).readline):
        if token.type == tokenize.COMMENT and PRYWATNA.search(token.string):
            wynik.append(f"{token.start[0]}: {token.string}")
    return wynik


def test_zaden_plik_nie_zawiera_prywatnej_sciezki() -> None:
    pliki = _pliki()
    assert SRC / "scripts" / "akty_eli.py" in pliki
    znalezione = {str(p.relative_to(SRC)): wynik for p in pliki if (wynik := _naruszenia(p))}
    assert not znalezione, f"prywatna ścieżka poza przykładem w opisie: {znalezione}"


@pytest.mark.parametrize(
    ("nazwa", "tresc", "naruszenie"),
    [
        ("kod.py", 'SCIEZKA = Path("/root/prywatny")\n', True),
        ("komentarz.py", "# /root/prywatny/dane\n", True),
        ("opis.py", '"""Przykład: /root/prywatny/dane."""\n', False),
        ("pomoc.py", 'parser.add_argument("--x", help="np. /root/prywatny")\n', False),
        ("ustawienia.toml", 'katalog = "/root/prywatny"\n', True),
        ("adres.py", 'URL = "https://example.com/root/x"\n', False),
    ],
)
def test_wzorzec_lapie_kod_i_pomija_przyklad_w_opisie(
    tmp_path: Path, nazwa: str, tresc: str, naruszenie: bool
) -> None:
    plik = tmp_path / nazwa
    plik.write_text(tresc, encoding="utf-8")

    assert bool(_naruszenia(plik)) is naruszenie
