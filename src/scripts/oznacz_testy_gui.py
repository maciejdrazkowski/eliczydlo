"""Marker `gui` i strażnik PySide6 dla plików testów GUI.

Plik testów jest „GUI”, gdy importuje PySide6 albo którykolwiek jego test
lub fikstura bierze argument `qtbot`/`qapp` (fikstury pytest-qt). Wykrycie
idzie po AST, nie po grepie: napis „PySide6” w docstringu albo w regule
testu architektury nie czyni pliku testem GUI.

Każdy taki plik dostaje na początku (za docstringiem i `from __future__`)
blok::

    import pytest

    pytest.importorskip("PySide6", reason=...)
    pytestmark = pytest.mark.gui

`importorskip` stoi PRZED importami Qt, więc bez PySide6 moduł pomija się
przy zbieraniu z jawnym powodem zamiast wywracać zbieranie błędem importu.
`pytestmark` pozwala odznaczyć te testy (`-m "not gui"`) w venv, który
PySide6 ma.

Zapis binarny z zachowaniem końców linii pliku (repo ma LF i CRLF, patrz
`tests/test_konce_linii.py`). Plik, który ma już blok, nie jest ruszany.

Użycie (z katalogu `src/`)::

    python scripts/oznacz_testy_gui.py            # oznacza, wypisuje listę
    python scripts/oznacz_testy_gui.py --sprawdz  # kod 1, gdy któremuś brak
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

KATALOG_TESTOW = Path(__file__).resolve().parents[1] / "tests"

ZNACZNIK = "pytestmark = pytest.mark.gui"
POWOD = "test GUI wymaga PySide6 (extras `gui`)"
FIKSTURY_QT = frozenset({"qtbot", "qapp"})


def _importowane_moduly(drzewo: ast.Module) -> set[str]:
    """Pełne nazwy importowanych modułów (`from a.b import c` daje `a.b`
    i `a.b.c`, bo `c` bywa podmodułem)."""
    moduly: set[str] = set()
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.Import):
            moduly.update(a.name for a in wezel.names)
        elif isinstance(wezel, ast.ImportFrom) and wezel.module and not wezel.level:
            moduly.add(wezel.module)
            moduly.update(f"{wezel.module}.{a.name}" for a in wezel.names)
    return moduly


def moduly_gui_z_qt(katalog_pakietu: Path) -> frozenset[str]:
    """Moduły `eliczydlo.gui.*`, których import ciągnie PySide6 — wprost
    albo przez inny moduł `gui` (domknięcie przechodnie). Test, który
    importuje taki moduł, bez PySide6 wywraca zbieranie tak samo jak test
    importujący PySide6 bezpośrednio (np. `gui.stan_aplikacji`)."""
    katalog_gui = katalog_pakietu / "gui"
    importy: dict[str, set[str]] = {}
    for plik in katalog_gui.rglob("*.py"):
        czesci = plik.relative_to(katalog_pakietu.parent).with_suffix("").parts
        nazwa = ".".join(czesci[:-1] if czesci[-1] == "__init__" else czesci)
        importy[nazwa] = _importowane_moduly(ast.parse(plik.read_bytes()))
    z_qt = {
        n for n, imp in importy.items() if any(m.split(".")[0] == "PySide6" for m in imp)
    }
    zmiana = True
    while zmiana:
        zmiana = False
        for nazwa, imp in importy.items():
            if nazwa not in z_qt and imp & z_qt:
                z_qt.add(nazwa)
                zmiana = True
    return frozenset(z_qt)


MODULY_GUI_Z_QT = moduly_gui_z_qt(KATALOG_TESTOW.parent / "eliczydlo")


def jest_testem_gui(drzewo: ast.Module) -> bool:
    """Import PySide6 (wprost albo przez moduł `eliczydlo.gui`, który go
    ciągnie) albo argument `qtbot`/`qapp` gdziekolwiek w pliku."""
    importy = _importowane_moduly(drzewo)
    if any(m.split(".")[0] == "PySide6" for m in importy) or importy & MODULY_GUI_Z_QT:
        return True
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef)):
            argumenty = wezel.args.posonlyargs + wezel.args.args + wezel.args.kwonlyargs
            if any(a.arg in FIKSTURY_QT for a in argumenty):
                return True
    return False


def _linia_wstawienia(drzewo: ast.Module) -> int:
    """Numer linii (od 0), przed którą wstawić blok: za docstringiem
    modułu i za importami `from __future__`."""
    linia = 0
    for instr in drzewo.body:
        docstring = (
            isinstance(instr, ast.Expr)
            and isinstance(instr.value, ast.Constant)
            and isinstance(instr.value.value, str)
            and instr is drzewo.body[0]
        )
        przyszlosc = isinstance(instr, ast.ImportFrom) and instr.module == "__future__"
        if not (docstring or przyszlosc):
            break
        assert instr.end_lineno is not None
        linia = instr.end_lineno
    return linia


def oznacz(dane: bytes, drzewo: ast.Module) -> bytes:
    nl = b"\r\n" if b"\r\n" in dane else b"\n"
    linie = dane.split(nl)
    poz = _linia_wstawienia(drzewo)
    blok = [
        b"import pytest",
        b"",
        f'pytest.importorskip("PySide6", reason="{POWOD}")'.encode("utf-8"),
        ZNACZNIK.encode("utf-8"),
    ]
    if poz > 0:
        blok = [b""] + blok
    if poz >= len(linie) or linie[poz].strip():
        blok = blok + [b""]
    return nl.join(linie[:poz] + blok + linie[poz:])


def _przypisania_pytestmark(drzewo: ast.Module) -> list[ast.Assign]:
    """Modułowe przypisania `pytestmark` w kolejności z pliku. Pytest bierze pod uwagę ostatnie, więc tylko ono się liczy."""
    return [
        w
        for w in drzewo.body
        if isinstance(w, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in w.targets)
    ]


def _zawiera_marker_gui(wezel: ast.AST) -> bool:
    return any(
        isinstance(w, ast.Attribute)
        and w.attr == "gui"
        and isinstance(w.value, ast.Attribute)
        and w.value.attr == "mark"
        and isinstance(w.value.value, ast.Name)
        and w.value.value.id == "pytest"
        for w in ast.walk(wezel)
    )


def ma_znacznik_gui(drzewo: ast.Module) -> bool:
    przypisania = _przypisania_pytestmark(drzewo)
    return bool(przypisania) and _zawiera_marker_gui(przypisania[-1].value)


def ma_inne_pytestmark(drzewo: ast.Module) -> bool:
    """Plik ma `pytestmark` bez markera gui na końcu. Blok dopisany na górze zostałby nadpisany,
    więc taki plik odmawia zamiast udawać, że jest oznaczony."""
    return bool(_przypisania_pytestmark(drzewo)) and not ma_znacznik_gui(drzewo)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sprawdz", action="store_true", help="tylko sprawdź, nic nie zapisuj")
    args = parser.parse_args(argv)

    brakujace: list[str] = []
    konflikty: list[str] = []
    oznaczone: list[str] = []
    wszystkie_gui: list[str] = []
    for plik in sorted(KATALOG_TESTOW.rglob("test_*.py")):
        dane = plik.read_bytes()
        drzewo = ast.parse(dane)
        if not jest_testem_gui(drzewo):
            continue
        wszystkie_gui.append(plik.name)
        if ma_znacznik_gui(drzewo):
            continue
        if ma_inne_pytestmark(drzewo):
            konflikty.append(plik.name)
            continue
        if args.sprawdz:
            brakujace.append(plik.name)
            continue
        plik.write_bytes(oznacz(dane, drzewo))
        oznaczone.append(plik.name)

    print(f"plików testów GUI: {len(wszystkie_gui)}")
    for nazwa in konflikty:
        print(f"KONFLIKT pytestmark bez markera gui (połącz ręcznie): {nazwa}")
    if args.sprawdz:
        for nazwa in brakujace:
            print(f"BRAK markera gui: {nazwa}")
        return 1 if brakujace or konflikty else 0
    print(f"oznaczono teraz: {len(oznaczone)}")
    for nazwa in oznaczone:
        print(f"  {nazwa}")
    return 1 if konflikty else 0


if __name__ == "__main__":
    sys.exit(main())
