"""Klasyfikator funkcji mutujących adaptera `klienci/polecenia.py`.

Wspólny pomocnik testów: korzysta z niego `web/test_web_pokrycie.py` (pokrycie
strony) i `test_zdalne_listy.py` (listy wywołań zdalnych okna).

Funkcja publiczna adaptera jest mutująca, gdy woła funkcję domenową z
`transakcja()`/`operacja()` albo pisze plik (`write_text`, `write_bytes`,
`open("w")`), także pośrednio, do dwóch poziomów w głąb. Do wyniku dochodzą
wpisy `DODATKOWE_MUTUJACE` z powodem.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.test_architektura import (
    PACKAGE_ROOT,
    SRC_ROOT,
    _cele_wywolan,
    _funkcje_mutujace,
    _mapa_importow,
    _otwiera_transakcje,
    _parsuj,
    _zapisuje_plik,
)
from tests.web.mapa_pokrycia import DODATKOWE_MUTUJACE, PODGLADY_W_PROBIE

POLECENIA = PACKAGE_ROOT / "klienci" / "polecenia.py"


def _funkcje_modulu(modul: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    sciezka = (SRC_ROOT / Path(*modul.split("."))).with_suffix(".py")
    if not sciezka.is_file():
        return {}
    return {
        n.name: n
        for n in _parsuj(sciezka).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _otwiera_do_zapisu(funkcja: ast.AST) -> bool:
    """`<cokolwiek>.open("w"|"wb"|"a"|"x"|"xb"…)` — zapis pliku przez `Path.open`
    (np. eksporty CSV `csv.writer`). `"x"` to wyłączne tworzenie: też zapis."""
    for node in ast.walk(funkcja):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "open":
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value[:1] in ("w", "a", "x"):
                    return True
    return False


def _z_operacja_lub_transakcja(funkcja: ast.AST) -> bool:
    for node in ast.walk(funkcja):
        if isinstance(node, ast.With):
            for pozycja in node.items:
                wyrazenie = pozycja.context_expr
                if isinstance(wyrazenie, ast.Call):
                    cel = wyrazenie.func
                    nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
                    if nazwa in ("operacja", "transakcja"):
                        return True
    return False


def _mutuje(
    modul: str,
    nazwa: str,
    domenowe: set[tuple[str, str]],
    glebokosc: int = 0,
    widziane: dict[tuple[str, str], int] | None = None,
) -> bool:
    """`widziane` pamięta najmniejszą głębokość, na której węzeł był już sprawdzony. Przy limicie głębokości
    węzeł na głębokości 2 nie schodzi w głąb, więc wynik zależy od tego, z jak płytka go widziano: ten sam węzeł
    osiągnięty płyciej trzeba przejrzeć ponownie, zamiast uznać go za sprawdzony."""
    widziane = {} if widziane is None else widziane
    sprawdzony = widziane.get((modul, nazwa))
    if sprawdzony is not None and sprawdzony <= glebokosc:
        return False
    widziane[(modul, nazwa)] = glebokosc
    if (modul, nazwa) in domenowe:
        return True
    funkcje = _funkcje_modulu(modul)
    funkcja = funkcje.get(nazwa)
    if funkcja is None:
        return False
    if _otwiera_transakcje(funkcja) or _zapisuje_plik(funkcja) or _otwiera_do_zapisu(funkcja) or _z_operacja_lub_transakcja(funkcja):
        return True
    if glebokosc >= 2:
        return False
    for node in ast.walk(funkcja):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funkcje and node.func.id != nazwa:
            if _mutuje(modul, node.func.id, domenowe, glebokosc + 1, widziane):
                return True
    mapa = _mapa_importow(_parsuj((SRC_ROOT / Path(*modul.split("."))).with_suffix(".py")))
    for _, cel in _cele_wywolan(funkcja, mapa):
        modul_celu, _, nazwa_celu = cel.rpartition(".")
        if modul_celu.startswith("eliczydlo.") and _mutuje(modul_celu, nazwa_celu, domenowe, glebokosc + 1, widziane):
            return True
    return False


def _mutuje_przez_pomocnika(
    wezel: ast.FunctionDef, drzewo: ast.Module, mapa: dict[str, str], domenowe: set[tuple[str, str]]
) -> bool:
    """Publiczny adapter woła prywatny pomocnik tego samego modułu, który pisze plik, otwiera transakcję
    albo woła funkcję domenową (do dwóch poziomów w głąb, jak `_mutuje`). Pomocnik nie trafia do wyniku,
    bo nie jest publiczny; liczy się przez adapter, który go woła."""
    pomocnicze = {n.name: n for n in drzewo.body if isinstance(n, ast.FunctionDef) and n.name.startswith("_")}

    def mutuje(funkcja: ast.FunctionDef, glebokosc: int) -> bool:
        if (
            _zapisuje_plik(funkcja)
            or _otwiera_do_zapisu(funkcja)
            or _otwiera_transakcje(funkcja)
            or _z_operacja_lub_transakcja(funkcja)
        ):
            return True
        for _, cel in _cele_wywolan(funkcja, mapa):
            modul, _, nazwa = cel.rpartition(".")
            if modul.startswith("eliczydlo.") and _mutuje(modul, nazwa, domenowe):
                return True
        if glebokosc >= 2:
            return False
        return any(
            mutuje(pomocnicze[n.func.id], glebokosc + 1)
            for n in ast.walk(funkcja)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in pomocnicze
            and pomocnicze[n.func.id] is not funkcja
        )

    return any(
        mutuje(pomocnicze[n.func.id], 0)
        for n in ast.walk(wezel)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in pomocnicze
    )


def funkcje_mutujace_adaptera() -> set[str]:
    """Publiczne funkcje `klienci/polecenia.py` o skutku trwałym (baza albo
    plik)."""
    drzewo = _parsuj(POLECENIA)
    mapa = _mapa_importow(drzewo)
    domenowe = _funkcje_mutujace()
    wynik: set[str] = set()
    for wezel in drzewo.body:
        if not isinstance(wezel, ast.FunctionDef) or wezel.name.startswith("_"):
            continue
        if _zapisuje_plik(wezel) or _otwiera_do_zapisu(wezel) or _mutuje_przez_pomocnika(wezel, drzewo, mapa, domenowe):
            wynik.add(wezel.name)
            continue
        for _, cel in _cele_wywolan(wezel, mapa):
            modul, _, nazwa = cel.rpartition(".")
            if modul.startswith("eliczydlo.") and _mutuje(modul, nazwa, domenowe):
                wynik.add(wezel.name)
                break
    # Adapter wołający INNY mutujący adapter tego samego modułu też mutuje
    # (np. `wystaw_fakture_z_formularza` -> `wystaw_fakture`).
    publiczne = {w.name: w for w in drzewo.body if isinstance(w, ast.FunctionDef) and not w.name.startswith("_")}
    zmieniono = True
    while zmieniono:
        zmieniono = False
        for nazwa, wezel in publiczne.items():
            if nazwa in wynik:
                continue
            if any(
                isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in wynik
                for n in ast.walk(wezel)
            ):
                wynik.add(nazwa)
                zmieniono = True
    return (wynik | set(DODATKOWE_MUTUJACE)) - set(PODGLADY_W_PROBIE)
