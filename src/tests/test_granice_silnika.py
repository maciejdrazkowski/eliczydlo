"""Granica nowego zakresu: bieg nowych katalogów nie ładuje starego pakietu.

Proces pytesta, w którym działa ten test, ma już w `sys.modules` stare importy
z innych testów, więc bieg nowego zakresu uruchamia się w osobnym procesie.
"""

import ast
import json
import os
import re
import subprocess
import sys
import textwrap
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.uklad import NOWE_KATALOGI, NOWE_PLIKI

_KATALOG_TESTOW = Path(__file__).resolve().parent
_ZAKAZANE_PAKIETY = ("eliczydlo.podatki", "eliczydlo.uslugi", "eliczydlo.core")
#: Ustawiane w procesie potomnym, żeby ten test nie uruchamiał biegu w nieskończoność.
_ZMIENNA_PROCESU = "ELICZYDLO_GRANICA_PROCES_POTOMNY"

# Proces potomny biegnie pytestem na podanych celach i zapisuje nazwy modułów
# z `sys.modules` dopiero po zakończeniu biegu, bo wtedy są już wszystkie importy.
KOD_PROCESU = """
import json
import sys

import pytest

plik_wynikow, *cele = sys.argv[1:]


class ZapisModulow:
    def pytest_sessionfinish(self, session):
        with open(plik_wynikow, "w", encoding="utf-8") as plik:
            json.dump(sorted(sys.modules), plik)


sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", *cele], plugins=[ZapisModulow()]))
"""


def _cele_nowego_zakresu() -> list[str]:
    """Ten plik oraz istniejące nowe katalogi i pliki; brakujące pomija."""
    cele = [str(Path(__file__).resolve())]
    cele += [str(_KATALOG_TESTOW / katalog) for katalog in NOWE_KATALOGI if (_KATALOG_TESTOW / katalog).is_dir()]
    cele += [
        str(_KATALOG_TESTOW / plik)
        for plik in NOWE_PLIKI
        if (_KATALOG_TESTOW / plik).is_file() and plik != Path(__file__).name
    ]
    return cele


def test_nowy_zakres_nie_laduje_starego_pakietu(tmp_path: Path) -> None:
    """Bieg nowego zakresu kończy się bez starego pakietu w `sys.modules`."""
    if os.environ.get(_ZMIENNA_PROCESU):
        pytest.skip("test działa w procesie potomnym, który sprawdza granicę")
    plik_wynikow = tmp_path / "moduly.json"
    wynik = subprocess.run(
        [sys.executable, "-c", KOD_PROCESU, str(plik_wynikow), *_cele_nowego_zakresu()],
        cwd=_KATALOG_TESTOW.parent,
        env={**os.environ, _ZMIENNA_PROCESU: "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )
    assert plik_wynikow.exists(), (
        "proces nowego zakresu nie doszedł do końca biegu\n"
        f"stdout:\n{wynik.stdout}\nstderr:\n{wynik.stderr}"
    )
    moduly: list[str] = json.loads(plik_wynikow.read_text(encoding="utf-8"))
    zakazane = [
        modul
        for modul in moduly
        if any(modul == pakiet or modul.startswith(pakiet + ".") for pakiet in _ZAKAZANE_PAKIETY)
    ]
    assert zakazane == [], f"bieg nowego zakresu załadował stary pakiet: {zakazane}"
    assert "tests.stare_fikstury" not in moduly


# ---------------------------------------------------------------------
# Strażnik granic nowego silnika. Czyta drzewo składni, nic nie importuje.
# ---------------------------------------------------------------------

#: Pakiety nowego silnika. Wszystko inne pod `eliczydlo` to stary kod, którego nowy nie importuje.
_NOWE_PAKIETY = frozenset({"silnik", "przepisy", "moduly", "operacje", "przeniesienie", "strona", "okno", "sekrety"})
#: Moduły używane przez stary i nowy program. Ich import nie łamie granicy starego i nowego kodu.
#: `okno_plik` to jawny wyjątek, bo działa przed startem pakietu: sam pilnuje, że importuje tylko bibliotekę standardową.
_WSPOLNE_MODULY = frozenset({"stan_firmy", "wejscie_cli", "okno_plik"})
#: Pakiet `proxy` działa jako osobny użytkownik, więc importuje tylko bibliotekę standardową, siebie i `bledy`.
#: Nie wchodzi na listę wspólnych: jego dataklasy mają pola `dict` i `float`, które reguła typów zabrania nowemu kodowi.
_PROXY_DOZWOLONE = frozenset({"bledy"})
#: Zamknięta lista modułów. Katalog spoza listy albo bez wpisu w spisie to naruszenie.
_MODULY_ZAMKNIETE = frozenset(
    {"rdzen", "pit", "ryczalt", "kpir", "vat", "faktury", "bank", "place", "zus", "ksiegi", "cit", "pcc", "ordynacja", "doradca"}
)
#: Tylko te moduły silnika wolno importować w regułach. Baza, kontekst i zapis zostają w usługach.
_SILNIK_DLA_REGUL = frozenset({"firma", "okres", "kwoty", "podstawa", "slad", "rachunek", "wybor", "odmowa"})
#: Biblioteka standardowa dozwolona w regułach. `__future__` to dyrektywa kompilatora, nie zależność.
_STDLIB_DLA_REGUL = frozenset({"__future__", "datetime", "decimal", "enum", "typing"})
_ARYTMETYKA = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)
_PORownania = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
#: Agregaty i zaokrąglenia liczą na wartościach, więc reguła oddaje je silnikowi.
_FUNKCJE_W_REGULE = frozenset({"sum", "min", "max", "abs", "round"})
#: Typy zakazane w polach dataclass. Kwoty są `Decimal`, a słownik zdejmuje kształt danych z typu.
_ZAKAZANE_TYPY = frozenset({"float", "dict", "Dict", "Any"})
#: Klasy bez kontroli pól. Ich typów, takich jak callbacki i porty, nie da się zapisać prostymi polami.
_KLASY_WYJATKOWE = frozenset(
    {"Kontekst", "KontekstProgramu", "ZrodloZobowiazan", "ZrodloTerminow", "ZrodloSpraw", "Porty"}
)
_POLA_WYJATKOWE = frozenset({("Wiersz", "regula")})
#: Początek instrukcji SQL. Napis o takim początku w kodzie to zapis do bazy.
_SQL = re.compile(
    r"^\s*(SELECT\s|INSERT\s.*?\bINTO\s|REPLACE\s.*?\bINTO\s|UPDATE\s+\S+\s+SET\s|DELETE\s+FROM\s"
    r"|PRAGMA\s|(CREATE|DROP|ALTER)\s+(TABLE|INDEX|VIEW|TRIGGER)\s)",
    re.IGNORECASE | re.DOTALL,
)
_ZATWIERDZANIE = frozenset({"commit", "rollback"})
_KORZEN_PAKIETU = _KATALOG_TESTOW.parent / "eliczydlo"


@dataclass(frozen=True, slots=True)
class Naruszenie:
    """Jedno naruszenie granicy: numer reguły, plik względem `src/`, linia i opis."""

    regula: str
    plik: str
    linia: int
    opis: str


@dataclass(frozen=True, slots=True)
class _Plik:
    """Plik po odczycie: nazwa pakietowa, czy jest pakietem i drzewo składni."""

    wzgledny: str
    nazwa: str
    jest_pakietem: bool
    drzewo: ast.Module


@dataclass(frozen=True, slots=True)
class _Przeglad:
    """Kontekst biegu: nazwa katalogu pakietu i wszystkie moduły oraz pakiety drzewa z przodkami."""

    pakiet: str
    znane: frozenset[str]


def _pod(nazwa: str, prefiks: str) -> bool:
    return nazwa == prefiks or nazwa.startswith(prefiks + ".")


def _linia(wezel: ast.AST) -> int:
    if isinstance(wezel, (ast.expr, ast.stmt)):
        return wezel.lineno
    return 1


def _wzgledny(sciezka: Path, korzen: Path) -> str:
    return sciezka.relative_to(korzen.parent).as_posix()


def _wczytaj(sciezka: Path, korzen: Path) -> _Plik:
    czesci = list(sciezka.relative_to(korzen.parent).with_suffix("").parts)
    jest_pakietem = czesci[-1] == "__init__"
    if jest_pakietem:
        czesci.pop()
    drzewo = ast.parse(sciezka.read_text(encoding="utf-8"), filename=_wzgledny(sciezka, korzen))
    return _Plik(
        wzgledny=_wzgledny(sciezka, korzen),
        nazwa=".".join(czesci),
        jest_pakietem=jest_pakietem,
        drzewo=drzewo,
    )


def _znane(pliki: list[_Plik]) -> frozenset[str]:
    """Moduły i pakiety drzewa z przodkami. Po nich widać, czy `from pakiet import x` importuje moduł."""
    znane: set[str] = set()
    for plik in pliki:
        czesci = plik.nazwa.split(".")
        znane.update(".".join(czesci[:i]) for i in range(1, len(czesci) + 1))
    return frozenset(znane)


def _klasa(nazwa: str, przeglad: _Przeglad) -> str:
    """Klasa modułu: `korzen`, `wspolny`, `nowy`, `stary` albo `obcy` (biblioteka spoza pakietu)."""
    if nazwa == przeglad.pakiet:
        return "korzen"
    if not _pod(nazwa, przeglad.pakiet):
        return "obcy"
    segment = nazwa.split(".")[1]
    if segment in _WSPOLNE_MODULY:
        return "wspolny"
    if segment in _NOWE_PAKIETY:
        return "nowy"
    return "stary"


def _stdlib(nazwa: str) -> bool:
    # `_typeshed` to tylko stuby dla typów, importowane pod `TYPE_CHECKING`, więc nie są zależnością.
    return nazwa.split(".")[0] in sys.stdlib_module_names or nazwa.split(".")[0] == "_typeshed"


def _rodzaj_czesci(czesc: str) -> str:
    """Rodzaj pliku w module po nazwie. Części `_<temat>` należą do tego samego rodzaju."""
    for rodzaj in ("dane", "podstawy", "reguly", "usluga", "baza", "operacje"):
        if czesc == rodzaj or czesc.startswith(rodzaj + "_"):
            return rodzaj
    return "inne"


def _w_modulu(nazwa: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    """`(m, rodzaj)` dla pliku modułu, `init` dla pakietu modułu i `spis` dla `moduly/spis.py`."""
    czesci = nazwa.split(".")
    if len(czesci) < 3 or czesci[0] != przeglad.pakiet or czesci[1] != "moduly":
        return None
    if len(czesci) == 3 and czesci[2] == "spis":
        return "", "spis"
    if len(czesci) == 3:
        return czesci[2], "init"
    if len(czesci) == 4:
        return czesci[2], _rodzaj_czesci(czesci[3])
    return None


def _cele(wezel: ast.Import | ast.ImportFrom, plik: _Plik, przeglad: _Przeglad) -> tuple[str, ...]:
    """Bezwzględne nazwy importowanych modułów. `from x import y` daje `x`, a `x.y` tylko gdy to moduł."""
    if isinstance(wezel, ast.Import):
        return tuple(alias.name for alias in wezel.names)
    czesci = plik.nazwa.split(".")
    pakiet_pliku = czesci if plik.jest_pakietem else czesci[:-1]
    prefiks = pakiet_pliku[: len(pakiet_pliku) - (wezel.level - 1)] if wezel.level else []
    modul = ".".join(prefiks + (wezel.module.split(".") if wezel.module else []))
    if not modul:
        return ()
    cele = [modul]
    for alias in wezel.names:
        kandydat = f"{modul}.{alias.name}"
        if kandydat in przeglad.znane:
            cele.append(kandydat)
    return tuple(cele)


def _importy(wezel: ast.AST, w_funkcji: bool = False) -> Iterator[tuple[ast.Import | ast.ImportFrom, bool]]:
    """Wszystkie importy z flagą, czy stoją w funkcji. Import w funkcji nie tworzy cyklu przy starcie."""
    for dziecko in ast.iter_child_nodes(wezel):
        if isinstance(dziecko, (ast.Import, ast.ImportFrom)):
            yield dziecko, w_funkcji
        else:
            funkcja = isinstance(dziecko, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            yield from _importy(dziecko, w_funkcji or funkcja)


def _wyjatek_importu(plik: _Plik, cel: str, przeglad: _Przeglad) -> bool:
    """Kopia bazy ustala firmę z `stan_firmy`. Tylko ten jeden import z tego pliku jest dozwolony."""
    return plik.nazwa == f"{przeglad.pakiet}.silnik.baza.kopia" and cel == f"{przeglad.pakiet}.stan_firmy"


def _blad_importu(plik: _Plik, cel: str, w_funkcji: bool, przeglad: _Przeglad) -> tuple[str, str] | None:
    """Pierwsze naruszenie importu `cel` z `plik`: para (reguła, opis) albo `None`."""
    if _wyjatek_importu(plik, cel, przeglad):
        return None
    if _pod(plik.nazwa, f"{przeglad.pakiet}.proxy"):
        return _blad_proxy(cel, przeglad)
    klasa_pliku = _klasa(plik.nazwa, przeglad)
    klasa_celu = _klasa(cel, przeglad)
    if klasa_pliku == "stary" and klasa_celu == "nowy":
        return "1.granica", f"stary kod importuje nowy pakiet {cel}"
    if klasa_pliku == "nowy" and klasa_celu == "stary":
        return "1.granica", f"nowy kod importuje stary pakiet {cel}"
    if klasa_pliku == "wspolny":
        return _blad_wspolnego(plik, cel, w_funkcji, klasa_celu, przeglad)
    if klasa_pliku != "nowy":
        return None
    segment = plik.nazwa.split(".")[1]
    if segment in ("silnik", "przepisy"):
        return _blad_silnika(segment, cel, przeglad)
    if segment == "moduly":
        return _blad_modulu(plik, cel, przeglad)
    if segment in ("operacje", "strona"):
        return _blad_bazy(cel, przeglad)
    return None


def _blad_proxy(cel: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    """Proxy importuje tylko bibliotekę standardową, własny pakiet i listę `_PROXY_DOZWOLONE`."""
    dozwolone = (f"{przeglad.pakiet}.proxy", *(f"{przeglad.pakiet}.{modul}" for modul in _PROXY_DOZWOLONE))
    if _stdlib(cel) or any(_pod(cel, prefiks) for prefiks in dozwolone):
        return None
    return "1.proxy", f"proxy importuje {cel}, a może tylko bibliotekę standardową, własny pakiet i bledy"


def _blad_wspolnego(
    plik: _Plik, cel: str, w_funkcji: bool, klasa_celu: str, przeglad: _Przeglad
) -> tuple[str, str] | None:
    if plik.nazwa == f"{przeglad.pakiet}.stan_firmy":
        if klasa_celu == "obcy":
            if _stdlib(cel):
                return None
            return "1.stdlib", f"stan_firmy importuje spoza biblioteki standardowej: {cel}"
        if klasa_celu == "korzen":
            return None
        return "1.granica", f"stan_firmy importuje pakiet {cel}, a ma tylko bibliotekę standardową"
    if plik.nazwa == f"{przeglad.pakiet}.wejscie_cli":
        if not w_funkcji and klasa_celu in ("stary", "nowy"):
            return "1.granica", f"wejscie_cli importuje program {cel} poza funkcją"
    if plik.nazwa == f"{przeglad.pakiet}.okno_plik":
        if klasa_celu == "obcy" and _stdlib(cel):
            return None
        return "1.okno", f"okno_plik importuje {cel}, a ma tylko bibliotekę standardową"
    return None


def _blad_silnika(segment: str, cel: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    dozwolone = ("silnik",) if segment == "silnik" else ("silnik", "przepisy")
    if _pod(cel, przeglad.pakiet):
        if cel == przeglad.pakiet or cel.split(".")[1] in dozwolone:
            return None
        return "1.silnik", f"{segment} importuje {cel}"
    if _stdlib(cel):
        return None
    return "1.stdlib", f"{segment} importuje spoza biblioteki standardowej: {cel}"


def _blad_modulu(plik: _Plik, cel: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    if cel == f"{przeglad.pakiet}.moduly.spis" and plik.nazwa != cel:
        return "1.spis", f"{plik.nazwa} importuje spis, a moduł go nie importuje"
    wlasny = _w_modulu(plik.nazwa, przeglad)
    if wlasny is None or wlasny[1] == "spis":
        return None
    m_wlasny, rodzaj = wlasny
    if rodzaj == "reguly":
        return _blad_reguly(cel, przeglad)
    if rodzaj == "usluga":
        return _blad_uslugi(cel, m_wlasny, przeglad)
    if rodzaj == "operacje":
        return _blad_bazy(cel, przeglad)
    return None


def _blad_reguly(cel: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    """Reguła importuje tylko wybrane moduły silnika, dane, podstawy i reguły modułów oraz bibliotekę standardową."""
    pakiet = przeglad.pakiet
    if not _pod(cel, pakiet):
        if cel.split(".")[0] in _STDLIB_DLA_REGUL:
            return None
        return "1.reguly", f"reguly importuje spoza listy: {cel}"
    if cel in (pakiet, f"{pakiet}.silnik"):
        return None
    czesci = cel.split(".")
    if czesci[1] == "silnik":
        if czesci[2] in _SILNIK_DLA_REGUL:
            return None
        return "1.reguly", f"reguly importuje silnik spoza listy: {cel}"
    if czesci[1] == "moduly":
        if len(czesci) == 2:
            return None
        wynik = _w_modulu(cel, przeglad)
        if wynik is not None and (wynik[1] == "init" or wynik[1] in ("dane", "podstawy", "reguly")):
            return None
        return "1.reguly", f"reguly importuje {cel}"
    return "1.reguly", f"reguly importuje spoza listy: {cel}"


def _blad_uslugi(cel: str, m_wlasny: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    """Usługa z innego modułu tylko przez `usluga`, `usluga_<temat>` i `reguly`. Operacje importuje usługa, nie odwrotnie."""
    pakiet = przeglad.pakiet
    if _pod(cel, f"{pakiet}.operacje"):
        return "1.usluga", f"usluga importuje operacje: {cel}"
    if not _pod(cel, pakiet):
        return None
    czesci = cel.split(".")
    if len(czesci) == 2 or czesci[1] != "moduly":
        return None
    wynik = _w_modulu(cel, przeglad)
    if wynik is None:
        return None
    m_cel, rodzaj = wynik
    if m_cel == m_wlasny:
        if rodzaj == "operacje":
            return "1.usluga", f"usluga importuje operacje własnego modułu: {cel}"
        return None
    if rodzaj in ("init", "usluga", "reguly"):
        return None
    return "1.usluga", f"usluga importuje z innego modułu {cel}, wolno usluga, usluga_<temat> i reguly"


def _blad_bazy(cel: str, przeglad: _Przeglad) -> tuple[str, str] | None:
    """Operacje i strona nie importują bazy modułu, tylko jego usługi."""
    wynik = _w_modulu(cel, przeglad)
    if wynik is not None and wynik[1] == "baza":
        return "1.operacje", f"operacje i strona nie importują bazy modułu: {cel}"
    return None


def _ostatnia_nazwa(wezel: ast.expr) -> str:
    if isinstance(wezel, ast.Name):
        return wezel.id
    if isinstance(wezel, ast.Attribute):
        return wezel.attr
    return ""


def _arytmetyka(plik: _Plik) -> list[tuple[str, int, str]]:
    """Reguła nie liczy: bez operatorów na wartościach, porównań liczbowych, agregatów i czasu z systemu."""
    znalezione: list[tuple[str, int, str]] = []
    for wezel in ast.walk(plik.drzewo):
        if isinstance(wezel, ast.BinOp) and isinstance(wezel.op, _ARYTMETYKA):
            znalezione.append(("2", wezel.lineno, f"operator {type(wezel.op).__name__} na wartościach"))
        elif isinstance(wezel, ast.AugAssign) and isinstance(wezel.op, _ARYTMETYKA):
            znalezione.append(("2", wezel.lineno, f"operator {type(wezel.op).__name__} w przypisaniu"))
        elif isinstance(wezel, ast.Compare) and any(isinstance(op, _PORownania) for op in wezel.ops):
            znalezione.append(("2", wezel.lineno, "porównanie < <= > >= na wartościach"))
        elif isinstance(wezel, ast.Call) and isinstance(wezel.func, ast.Name) and wezel.func.id in _FUNKCJE_W_REGULE:
            znalezione.append(("2", wezel.lineno, f"funkcja {wezel.func.id} na wartościach"))
        elif isinstance(wezel, ast.Attribute) and wezel.attr == "quantize":
            znalezione.append(("2", wezel.lineno, "metoda quantize"))
        elif isinstance(wezel, ast.Attribute) and wezel.attr in ("today", "now"):
            klasa = _ostatnia_nazwa(wezel.value)
            if klasa in ("date", "datetime"):
                znalezione.append(("2", wezel.lineno, f"{klasa}.{wezel.attr} zamiast dnia z rachunku"))
    return znalezione


def _dataklasa(klasa: ast.ClassDef) -> bool:
    for dekorator in klasa.decorator_list:
        cel = dekorator.func if isinstance(dekorator, ast.Call) else dekorator
        if isinstance(cel, ast.Name) and cel.id == "dataclass":
            return True
        if isinstance(cel, ast.Attribute) and cel.attr == "dataclass":
            return True
    return False


def _zakazane_typy(adnotacja: ast.expr) -> list[str]:
    if isinstance(adnotacja, ast.Constant) and isinstance(adnotacja.value, str):
        try:
            adnotacja = ast.parse(adnotacja.value, mode="eval").body
        except SyntaxError:
            return ["adnotację tekstową, której nie da się odczytać"]
    znalezione: list[str] = []
    for wezel in ast.walk(adnotacja):
        if isinstance(wezel, ast.Name) and wezel.id in _ZAKAZANE_TYPY:
            znalezione.append(wezel.id)
        elif isinstance(wezel, ast.Attribute) and wezel.attr in _ZAKAZANE_TYPY:
            znalezione.append(wezel.attr)
    return znalezione


def _pola_dataklas(plik: _Plik) -> list[tuple[str, int, str]]:
    znalezione: list[tuple[str, int, str]] = []
    for klasa in ast.walk(plik.drzewo):
        if not isinstance(klasa, ast.ClassDef) or klasa.name in _KLASY_WYJATKOWE or not _dataklasa(klasa):
            continue
        for stmt in klasa.body:
            if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
                continue
            if (klasa.name, stmt.target.id) in _POLA_WYJATKOWE:
                continue
            for typ in _zakazane_typy(stmt.annotation):
                znalezione.append(("3", stmt.lineno, f"pole {klasa.name}.{stmt.target.id} używa {typ}"))
    return znalezione


def _sql_wolno(nazwa: str, przeglad: _Przeglad) -> bool:
    wynik = _w_modulu(nazwa, przeglad)
    if wynik is not None and wynik[1] == "baza":
        return True
    return (
        _pod(nazwa, f"{przeglad.pakiet}.silnik.baza")
        or nazwa == f"{przeglad.pakiet}.silnik.dziennik"
        or _pod(nazwa, f"{przeglad.pakiet}.przeniesienie")
    )


def _sql_i_zatwierdzenia(plik: _Plik, przeglad: _Przeglad) -> list[tuple[str, int, str]]:
    """SQL tylko w bazie modułu, `silnik/baza`, `silnik/dziennik.py` i `przeniesienie`. Zatwierdzenie tylko w transakcji i bazie silnika."""
    wolno_sql = _sql_wolno(plik.nazwa, przeglad)
    wolno_zatwierdzenie = plik.nazwa == f"{przeglad.pakiet}.silnik.transakcja" or _pod(
        plik.nazwa, f"{przeglad.pakiet}.silnik.baza"
    )
    # Docstring i fragmenty f-napisu pomija się tu, a f-napis bierze się w całości niżej.
    pominiete: set[ast.AST] = set()
    for wezel in ast.walk(plik.drzewo):
        if isinstance(wezel, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and wezel.body:
            pierwszy = wezel.body[0]
            if isinstance(pierwszy, ast.Expr) and isinstance(pierwszy.value, ast.Constant):
                pominiete.add(pierwszy.value)
        elif isinstance(wezel, ast.JoinedStr):
            pominiete.update(wezel.values)
    znalezione: list[tuple[str, int, str]] = []
    for wezel in ast.walk(plik.drzewo):
        tekst: str | None = None
        if isinstance(wezel, ast.Constant) and isinstance(wezel.value, str) and wezel not in pominiete:
            tekst = wezel.value
        elif isinstance(wezel, ast.JoinedStr):
            tekst = "".join(
                czesc.value
                for czesc in wezel.values
                if isinstance(czesc, ast.Constant) and isinstance(czesc.value, str)
            )
        if tekst is not None and not wolno_sql and _SQL.match(tekst):
            znalezione.append(("4.sql", _linia(wezel), "zapis SQL poza bazą modułu, silnik/baza, silnik/dziennik i przeniesienie"))
        if isinstance(wezel, ast.Attribute) and wezel.attr in _ZATWIERDZANIE and not wolno_zatwierdzenie:
            znalezione.append(("4.zatwierdzenie", wezel.lineno, f"{wezel.attr} poza transakcją"))
    return znalezione


def _kody_odmow(drzewo: ast.Module) -> frozenset[str] | None:
    """Kody z przypisania `KODY_ODMOW` w tym pliku albo `None`, gdy go nie ma."""
    wynik: frozenset[str] | None = None
    for stmt in drzewo.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(cel, ast.Name) and cel.id == "KODY_ODMOW" for cel in stmt.targets):
            wartosc: ast.expr = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "KODY_ODMOW":
            if stmt.value is None:
                continue
            wartosc = stmt.value
        else:
            continue
        wynik = frozenset(w.value for w in ast.walk(wartosc) if isinstance(w, ast.Constant) and isinstance(w.value, str))
    return wynik


def _odmowy(plik: _Plik) -> list[tuple[str, int, str]]:
    """Kod w `Odmowa(...)` jest napisem wpisanym wprost i stoi w `KODY_ODMOW` tego samego pliku."""
    kody = _kody_odmow(plik.drzewo)
    znalezione: list[tuple[str, int, str]] = []
    for wezel in ast.walk(plik.drzewo):
        if not (isinstance(wezel, ast.Call) and isinstance(wezel.func, ast.Name) and wezel.func.id == "Odmowa"):
            continue
        kod: ast.expr | None = wezel.args[0] if wezel.args else None
        if kod is None:
            kod = next((slowo.value for slowo in wezel.keywords if slowo.arg == "kod"), None)
        if kod is None:
            znalezione.append(("5.odmowa", wezel.lineno, "Odmowa bez kodu"))
        elif not (isinstance(kod, ast.Constant) and isinstance(kod.value, str)):
            znalezione.append(("5.odmowa", wezel.lineno, "kod w Odmowa nie jest napisem wpisanym wprost"))
        elif kody is None:
            znalezione.append(("5.odmowa", wezel.lineno, "plik zgłasza Odmowa, a nie ma KODY_ODMOW"))
        elif kod.value not in kody:
            znalezione.append(("5.odmowa", wezel.lineno, f"kodu {kod.value} nie ma w KODY_ODMOW tego pliku"))
    return znalezione


def _spis_katalogow(korzen: Path, pliki: list[_Plik], przeglad: _Przeglad) -> list[Naruszenie]:
    """Każdy katalog w `moduly/` ma nazwę z listy zamkniętej i jest importowany w `moduly/spis.py`."""
    katalog = korzen / "moduly"
    if not katalog.is_dir():
        return []
    zapisane: set[str] = set()
    for plik in pliki:
        if plik.nazwa != f"{przeglad.pakiet}.moduly.spis":
            continue
        for wezel, _ in _importy(plik.drzewo):
            for cel in _cele(wezel, plik, przeglad):
                czesci = cel.split(".")
                if len(czesci) >= 3 and _pod(cel, f"{przeglad.pakiet}.moduly"):
                    zapisane.add(czesci[2])
    znalezione: list[Naruszenie] = []
    for podkatalog in sorted(katalog.iterdir()):
        if not podkatalog.is_dir() or podkatalog.name.startswith((".", "__")):
            continue
        if podkatalog.name not in _MODULY_ZAMKNIETE:
            opis = "katalog spoza listy zamkniętej modułów"
        elif podkatalog.name not in zapisane:
            opis = "katalog nie jest importowany w moduly/spis.py"
        else:
            continue
        znalezione.append(Naruszenie("5.spis", _wzgledny(podkatalog, korzen), 1, f"{opis}: {podkatalog.name}"))
    return znalezione


def _sciezka_do(graf: dict[str, tuple[str, ...]], start: str) -> list[str] | None:
    """Najkrótsza ścieżka `start -> ... -> start` po krawędziach grafu, albo `None`."""
    kolejka: deque[list[str]] = deque([[start]])
    odwiedzone: set[str] = set()
    while kolejka:
        sciezka = kolejka.popleft()
        for nastepny in graf.get(sciezka[-1], ()):
            if nastepny == start:
                return [*sciezka, start]
            if nastepny not in odwiedzone:
                odwiedzone.add(nastepny)
                kolejka.append([*sciezka, nastepny])
    return None


def _cykle_uslug(pliki: list[_Plik], przeglad: _Przeglad) -> list[Naruszenie]:
    """Importy między plikami `usluga*` na poziomie modułu nie tworzą cyklu."""
    uslugi = {
        plik.nazwa: plik
        for plik in pliki
        if (wynik := _w_modulu(plik.nazwa, przeglad)) is not None and wynik[1] == "usluga"
    }
    graf: dict[str, tuple[str, ...]] = {}
    for nazwa, plik in uslugi.items():
        cele: list[str] = []
        for wezel, w_funkcji in _importy(plik.drzewo):
            if not w_funkcji:
                cele.extend(cel for cel in _cele(wezel, plik, przeglad) if cel in uslugi and cel != nazwa)
        graf[nazwa] = tuple(dict.fromkeys(cele))
    znalezione: list[Naruszenie] = []
    widziane: set[frozenset[str]] = set()
    for start in sorted(graf):
        sciezka = _sciezka_do(graf, start)
        if sciezka is not None and frozenset(sciezka) not in widziane:
            widziane.add(frozenset(sciezka))
            znalezione.append(
                Naruszenie("1.cykl", uslugi[start].wzgledny, 1, "cykl importów usług: " + " -> ".join(sciezka))
            )
    return znalezione


def _naruszenia_pliku(plik: _Plik, przeglad: _Przeglad) -> list[Naruszenie]:
    znalezione: list[tuple[str, int, str]] = []
    for wezel, w_funkcji in _importy(plik.drzewo):
        for cel in _cele(wezel, plik, przeglad):
            blad = _blad_importu(plik, cel, w_funkcji, przeglad)
            if blad is not None:
                znalezione.append((blad[0], wezel.lineno, blad[1]))
    klasa = _klasa(plik.nazwa, przeglad)
    if klasa in ("nowy", "wspolny"):
        znalezione.extend(_pola_dataklas(plik))
    if klasa == "nowy":
        znalezione.extend(_sql_i_zatwierdzenia(plik, przeglad))
    wlasny = _w_modulu(plik.nazwa, przeglad)
    if wlasny is not None and wlasny[1] == "reguly":
        znalezione.extend(_arytmetyka(plik))
    if wlasny is not None and wlasny[1] != "spis":
        znalezione.extend(_odmowy(plik))
    return [Naruszenie(regula, plik.wzgledny, linia, opis) for regula, linia, opis in znalezione]


def naruszenia(korzen: Path) -> tuple[Naruszenie, ...]:
    """Naruszenia granic w katalogu pakietu `korzen`, posortowane po pliku i linii."""
    wynik: list[Naruszenie] = []
    pliki: list[_Plik] = []
    for sciezka in sorted(korzen.rglob("*.py")):
        if "__pycache__" in sciezka.parts:
            continue
        try:
            pliki.append(_wczytaj(sciezka, korzen))
        except SyntaxError as blad:
            wynik.append(Naruszenie("0.skladnia", _wzgledny(sciezka, korzen), blad.lineno or 1, f"plik nie czyta się jako Python: {blad.msg}"))
    przeglad = _Przeglad(pakiet=korzen.name, znane=_znane(pliki))
    for plik in pliki:
        wynik.extend(_naruszenia_pliku(plik, przeglad))
    wynik.extend(_cykle_uslug(pliki, przeglad))
    wynik.extend(_spis_katalogow(korzen, pliki, przeglad))
    return tuple(sorted(wynik, key=lambda n: (n.plik, n.linia, n.regula, n.opis)))


def _bieg(tmp_path: Path, pliki: dict[str, str]) -> tuple[Naruszenie, ...]:
    """Zapisuje pliki pod `tmp_path/eliczydlo` i zwraca naruszenia tego małego pakietu."""
    for wzgledny, tresc in pliki.items():
        cel = tmp_path / "eliczydlo" / wzgledny
        cel.parent.mkdir(parents=True, exist_ok=True)
        cel.write_text(textwrap.dedent(tresc), encoding="utf-8")
    return naruszenia(tmp_path / "eliczydlo")


def _reguly(wynik: tuple[Naruszenie, ...]) -> set[str]:
    return {naruszenie.regula for naruszenie in wynik}


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("core/x.py", "from eliczydlo.silnik import okres\n"),
        ("silnik/okres.py", "from eliczydlo.core import zegar\n"),
        ("stan_firmy.py", "from eliczydlo.core import zegar\n"),
        ("wejscie_cli.py", "from eliczydlo.strona import widok\n"),
    ],
)
def test_granica_zle_importy(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Zły fragment: stary importuje nowy, nowy stary, `stan_firmy` pakiet, `wejscie_cli` program przy starcie."""
    assert "1.granica" in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("stan_firmy.py", "import json\nfrom pathlib import Path\n"),
        ("wejscie_cli.py", "def uruchom():\n    from eliczydlo.strona import widok\n    return widok\n"),
        ("core/x.py", "from eliczydlo.stan_firmy import stan\n"),
    ],
)
def test_granica_dobre_importy(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Dobry fragment: `stan_firmy` ze standardem, import programu w funkcji `wejscie_cli`, stary bierze `stan_firmy`."""
    assert "1.granica" not in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    "zrodlo",
    ["from eliczydlo.silnik.odmowa import Odmowa\n", "import eliczydlo\n", "from eliczydlo.okno_plik import PLIK_OKNA\n"],
)
def test_okno_plik_zle_importy(tmp_path: Path, zrodlo: str) -> None:
    """Zły fragment: `okno_plik` importuje cokolwiek z `eliczydlo`, także siebie, bo ma być tylko biblioteką standardową."""
    assert "1.okno" in _reguly(_bieg(tmp_path, {"okno_plik.py": zrodlo}))


def test_okno_plik_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: `okno_plik` z biblioteki standardowej, a stary i nowy kod importują go bez naruszenia."""
    wynik = _reguly(
        _bieg(
            tmp_path,
            {
                "okno_plik.py": "import json\nfrom pathlib import Path\n",
                "strona/rama.py": "from eliczydlo.okno_plik import PLIK_OKNA\n",
                "core/x.py": "from eliczydlo.okno_plik import PLIK_OKNA\n",
            },
        )
    )
    assert "1.granica" not in wynik and "1.okno" not in wynik


def test_okno_plik_nie_importuje_eliczydlo() -> None:
    """Wyjątek dla `okno_plik` obowiązuje tylko, gdy sam plik nie importuje niczego z pakietu."""
    drzewo = ast.parse((_KORZEN_PAKIETU / "okno_plik.py").read_text(encoding="utf-8"))
    cele: list[str] = []
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.Import):
            cele.extend(alias.name for alias in wezel.names)
        elif isinstance(wezel, ast.ImportFrom):
            cele.append("." * wezel.level + (wezel.module or ""))
    assert [cel for cel in cele if cel.startswith(("eliczydlo", "."))] == []


@pytest.mark.parametrize(
    ("plik", "zrodlo", "regula"),
    [
        ("silnik/licz.py", "import yaml\n", "1.stdlib"),
        ("silnik/licz.py", "from eliczydlo.moduly.pit import usluga\n", "1.silnik"),
        ("przepisy/zbior.py", "from eliczydlo.operacje import wykonanie\n", "1.silnik"),
    ],
)
def test_silnik_i_przepisy_zle_importy(tmp_path: Path, plik: str, zrodlo: str, regula: str) -> None:
    """Zły fragment: zewnętrzna biblioteka albo pakiet spoza silnika w rdzeniu i przepisach."""
    assert regula in _reguly(_bieg(tmp_path, {plik: zrodlo}))


def test_silnik_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: biblioteka standardowa i moduły silnika."""
    zrodlo = "import decimal\nfrom eliczydlo.silnik.okres import Okres\n"
    wynik = _reguly(_bieg(tmp_path, {"silnik/licz.py": zrodlo}))
    assert "1.stdlib" not in wynik and "1.silnik" not in wynik


def test_kopia_bierze_stan_firmy(tmp_path: Path) -> None:
    """Dobry fragment: `silnik/baza/kopia.py` importuje `stan_firmy`, bo tylko ten import przechodzi przez `_wyjatek_importu`."""
    zrodlo = "from eliczydlo.stan_firmy import Stan\n"
    assert "1.silnik" not in _reguly(_bieg(tmp_path, {"silnik/baza/kopia.py": zrodlo}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("silnik/baza/zapis.py", "from eliczydlo.stan_firmy import Stan\n"),
        ("silnik/baza/kopia.py", "from eliczydlo.moduly.pit import usluga\n"),
        ("silnik/baza/kopia.py", "from eliczydlo.stan_firmy import Stan\nimport eliczydlo.moduly.pit\n"),
    ],
)
def test_kopia_bierze_tylko_stan_firmy_zle(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Zły fragment: wyjątek nie działa w innym pliku silnika, a `kopia.py` nie bierze innego pakietu."""
    assert "1.silnik" in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    "zrodlo",
    [
        "import sqlite3\n",
        "from eliczydlo.moduly.pit.baza import zapisz\n",
        "from eliczydlo.silnik.kontekst import Kontekst\n",
    ],
)
def test_reguly_importuja_tylko_liste(tmp_path: Path, zrodlo: str) -> None:
    """Zły fragment: reguła importuje spoza listy, czyli bazę, kontekst albo bibliotekę spoza listy."""
    assert "1.reguly" in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


def test_reguly_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: lista silnika, biblioteka z listy i dane oraz reguły modułów."""
    zrodlo = (
        "from __future__ import annotations\n"
        "from decimal import Decimal\n"
        "from eliczydlo.silnik.rachunek import Rachunek\n"
        "from eliczydlo.moduly.pit.dane import Wejscie\n"
        "from eliczydlo.moduly.pit.reguly_x import y\n"
        "KWOTA = Decimal('1.00')\n"
    )
    assert "1.reguly" not in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


@pytest.mark.parametrize(
    "zrodlo",
    [
        "from eliczydlo.moduly.zus.baza import x\n",
        "from eliczydlo.moduly.zus.dane import Y\n",
        "from eliczydlo.operacje import wykonanie\n",
        "from eliczydlo.moduly.pit.operacje import OPERACJE\n",
    ],
)
def test_usluga_zle_importy(tmp_path: Path, zrodlo: str) -> None:
    """Zły fragment: usługa woła bazę albo dane innego modułu, operacje albo operacje własnego modułu."""
    assert "1.usluga" in _reguly(_bieg(tmp_path, {"moduly/pit/usluga.py": zrodlo}))


def test_usluga_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: usługa innego modułu przez `usluga` i `reguly`, własna baza i silnik."""
    zrodlo = (
        "from eliczydlo.moduly.zus.usluga import z\n"
        "from eliczydlo.moduly.zus.reguly import r\n"
        "from eliczydlo.moduly.pit.baza import s\n"
        "from eliczydlo.silnik.kontekst import Kontekst\n"
    )
    assert "1.usluga" not in _reguly(_bieg(tmp_path, {"moduly/pit/usluga.py": zrodlo}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("operacje/wykonanie.py", "from eliczydlo.moduly.pit.baza import zapisz\n"),
        ("strona/widok.py", "from eliczydlo.moduly.pit import baza\n"),
    ],
)
def test_operacje_i_strona_bez_bazy_modulu(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Zły fragment: operacje i strona importują bazę modułu, także przez `from pakiet import baza`."""
    assert "1.operacje" in _reguly(_bieg(tmp_path, {plik: zrodlo, "moduly/pit/baza.py": ""}))


def test_operacje_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: operacje importują usługę modułu."""
    zrodlo = "from eliczydlo.moduly.pit.usluga import f\n"
    assert "1.operacje" not in _reguly(_bieg(tmp_path, {"operacje/wykonanie.py": zrodlo}))


@pytest.mark.parametrize(
    "zrodlo",
    [
        "from eliczydlo.core import config\n",
        "import httpx\n",
        "from eliczydlo.klienci import sesja\n",
    ],
)
def test_proxy_zle_importy(tmp_path: Path, zrodlo: str) -> None:
    """Zły fragment: proxy importuje program, bibliotekę spoza standardowej albo klienta."""
    assert "1.proxy" in _reguly(_bieg(tmp_path, {"proxy/serwer.py": zrodlo}))


def test_proxy_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: biblioteka standardowa, własny pakiet i odmowy z `bledy`."""
    zrodlo = (
        "from __future__ import annotations\n"
        "import asyncio\n"
        "from eliczydlo.bledy import KonfiguracjaError\n"
        "from eliczydlo.proxy.serwer import Proxy\n"
    )
    assert "1.proxy" not in _reguly(_bieg(tmp_path, {"proxy/__main__.py": zrodlo}))


def test_spis_zle_importy(tmp_path: Path) -> None:
    """Zły fragment: moduł importuje `moduly/spis.py`."""
    zrodlo = "from eliczydlo.moduly.spis import WYBORY\n"
    assert "1.spis" in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


def test_spis_dobre_importy(tmp_path: Path) -> None:
    """Dobry fragment: spis importuje moduły, a katalog jest w spisie."""
    wynik = _reguly(
        _bieg(
            tmp_path,
            {"moduly/spis.py": "from eliczydlo.moduly.pit import usluga\n", "moduly/pit/usluga.py": ""},
        )
    )
    assert "1.spis" not in wynik and "5.spis" not in wynik


@pytest.mark.parametrize(
    "pliki",
    [
        {
            "moduly/pit/usluga.py": "from eliczydlo.moduly.pit.usluga_x import a\n",
            "moduly/pit/usluga_x.py": "from eliczydlo.moduly.pit.usluga import b\n",
        },
        {
            "moduly/pit/usluga.py": "from eliczydlo.moduly.zus import usluga as z\n",
            "moduly/zus/usluga.py": "from eliczydlo.moduly.pit import usluga as p\n",
        },
    ],
)
def test_usluga_bez_cyklu(tmp_path: Path, pliki: dict[str, str]) -> None:
    """Zły fragment: dwa pliki `usluga*` importują się nawzajem, w tym przez dwa moduły."""
    assert "1.cykl" in _reguly(_bieg(tmp_path, pliki))


def test_usluga_bez_cyklu_dobry_uklad(tmp_path: Path) -> None:
    """Dobry fragment: import w jedną stronę bez powrotu."""
    pliki = {
        "moduly/pit/usluga.py": "from eliczydlo.moduly.pit.usluga_x import a\n",
        "moduly/pit/usluga_x.py": "x = 1\n",
    }
    assert "1.cykl" not in _reguly(_bieg(tmp_path, pliki))


@pytest.mark.parametrize(
    "zrodlo",
    [
        "x = a + b\n",
        "ok = a < b\n",
        "s = sum(xs)\n",
        "m = min(a, b)\n",
        "from datetime import date\nd = date.today()\n",
        "from datetime import datetime\nn = datetime.now()\n",
        "q = v.quantize(Decimal('0.01'))\n",
        "y = 1\ny *= 2\n",
    ],
)
def test_reguly_bez_arytmetyki(tmp_path: Path, zrodlo: str) -> None:
    """Zły fragment: operator, porównanie, agregat, quantize albo czas z systemu w regule."""
    assert "2" in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


def test_reguly_bez_arytmetyki_dobry_zapis(tmp_path: Path) -> None:
    """Dobry fragment: stała `Decimal` i porównanie równości."""
    zrodlo = "from decimal import Decimal\nKWOTA = Decimal('1.00')\nczy = KWOTA == KWOTA\n"
    assert "2" not in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


_SZABLON_POLA = (
    "from dataclasses import dataclass\n"
    "from decimal import Decimal\n"
    "import typing\n"
    "from typing import Any\n"
    "\n"
    "@dataclass(frozen=True, slots=True)\n"
    "class Pozycja:\n"
    "    pole: {typ}\n"
)


@pytest.mark.parametrize("typ", ["float", "dict[str, int]", "Any", "typing.Any", "tuple[Decimal, dict]"])
def test_pola_dataclass_bez_float_dict_any(tmp_path: Path, typ: str) -> None:
    """Zły fragment: pole dataclass typu float, dict albo Any."""
    assert "3" in _reguly(_bieg(tmp_path, {"silnik/zapis.py": _SZABLON_POLA.format(typ=typ)}))


@pytest.mark.parametrize("typ", ["Decimal", "tuple[Decimal, ...]", "str | None"])
def test_pola_dataclass_dobre_typy(tmp_path: Path, typ: str) -> None:
    """Dobry fragment: `Decimal`, krotka i wartość opcjonalna."""
    assert "3" not in _reguly(_bieg(tmp_path, {"silnik/zapis.py": _SZABLON_POLA.format(typ=typ)}))


def test_pola_dataclass_wyjatki(tmp_path: Path) -> None:
    """Dobry fragment: wyjątki z listy pól, a zakazane pole zwykłej klasy nadal łapie."""
    dobre = (
        "from dataclasses import dataclass\n"
        "from typing import Any\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class Kontekst:\n"
        "    config: dict\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class Wiersz:\n"
        "    regula: Any\n"
    )
    zle = (
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class Wiersz:\n"
        "    kwota: dict\n"
    )
    assert "3" not in _reguly(_bieg(tmp_path / "dobre", {"silnik/zapis.py": dobre}))
    assert "3" in _reguly(_bieg(tmp_path / "zle", {"silnik/zapis.py": zle}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("moduly/pit/usluga.py", 'def f(c):\n    return c.execute("SELECT id FROM t")\n'),
        ("silnik/kontekst.py", 'X = "DELETE FROM t"\n'),
        ("silnik/licz.py", 'Q = f"INSERT INTO t VALUES ({x})"\n'),
        ("strona/widok.py", 'Q = "SELECT id FROM t"\n'),
    ],
)
def test_sql_poza_miejscem_zle(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Zły fragment: SQL w usłudze, w kontekście i w f-napisie poza bazą."""
    assert "4.sql" in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("moduly/pit/baza.py", 'def f(c):\n    return c.execute("SELECT id FROM t")\n'),
        ("silnik/baza/zapis.py", 'def f(c):\n    return c.execute("SELECT id FROM t")\n'),
        ("silnik/dziennik.py", 'Q = "INSERT INTO dziennik_zdarzen VALUES (?)"\n'),
        ("moduly/pit/usluga.py", '"""SELECT id FROM t opisuje tabelę."""\n'),
        ("przeniesienie/cel.py", 'def f(c):\n    return c.execute("SELECT id FROM t")\n'),
    ],
)
def test_sql_w_dozwolonym_miejscu(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Dobry fragment: SQL w bazie modułu, w `silnik/baza`, w dzienniku, w `przeniesienie` i w docstringu."""
    assert "4.sql" not in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("silnik/dziennik.py", "def f(c):\n    c.commit()\n"),
        ("moduly/pit/baza.py", "def f(c):\n    c.rollback()\n"),
        ("przeniesienie/cel.py", "def f(c):\n    c.commit()\n"),
    ],
)
def test_zatwierdzenie_poza_transakcja_zle(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Zły fragment: commit w dzienniku i rollback w bazie modułu."""
    assert "4.zatwierdzenie" in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    ("plik", "zrodlo"),
    [
        ("silnik/transakcja.py", "def f(c):\n    c.commit()\n"),
        ("silnik/baza/zapis.py", "def f(c):\n    c.rollback()\n"),
    ],
)
def test_zatwierdzenie_w_transakcji_dobre(tmp_path: Path, plik: str, zrodlo: str) -> None:
    """Dobry fragment: commit i rollback w `silnik/transakcja.py` i w `silnik/baza`."""
    assert "4.zatwierdzenie" not in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize(
    "zrodlo",
    [
        'KODY_ODMOW = ("pit.a",)\n\ndef f():\n    raise Odmowa("pit.b", "x", "y")\n',
        'KODY_ODMOW = ("pit.a",)\n\ndef f(k):\n    raise Odmowa(k, "x", "y")\n',
        'def f():\n    raise Odmowa("pit.a", "x", "y")\n',
    ],
)
def test_odmowa_kod_zle(tmp_path: Path, zrodlo: str) -> None:
    """Zły fragment: kod spoza KODY_ODMOW, kod nie wpisany wprost albo brak KODY_ODMOW w pliku."""
    assert "5.odmowa" in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


def test_odmowa_kod_dobry(tmp_path: Path) -> None:
    """Dobry fragment: kod wpisany wprost, w KODY_ODMOW tego pliku, także jako słowo kluczowe."""
    zrodlo = (
        'KODY_ODMOW = frozenset({"pit.a"})\n\n'
        'def f():\n    raise Odmowa(kod="pit.a", komunikat="x", co_dalej="y")\n'
    )
    assert "5.odmowa" not in _reguly(_bieg(tmp_path, {"moduly/pit/reguly.py": zrodlo}))


@pytest.mark.parametrize("plik", ["moduly/rdzen/przepisy.py", "moduly/rdzen/baza.py", "moduly/rdzen/__init__.py"])
def test_odmowa_kod_w_kazdym_pliku_modulu_zle(tmp_path: Path, plik: str) -> None:
    """Zły fragment: plik modułu, nie tylko reguly i usluga, zgłasza Odmowa bez KODY_ODMOW."""
    zrodlo = 'def f():\n    raise Odmowa("rdzen.przepis_wejscie", "x", "y")\n'
    assert "5.odmowa" in _reguly(_bieg(tmp_path, {plik: zrodlo}))


@pytest.mark.parametrize("plik", ["moduly/rdzen/przepisy.py", "moduly/rdzen/baza.py"])
def test_odmowa_kod_w_kazdym_pliku_modulu_dobry(tmp_path: Path, plik: str) -> None:
    """Dobry fragment: kod wpisany wprost i stoi w KODY_ODMOW tego samego pliku modułu."""
    zrodlo = (
        'KODY_ODMOW = ("rdzen.przepis_wejscie",)\n\n'
        'def f():\n    raise Odmowa(kod="rdzen.przepis_wejscie", komunikat="x", co_dalej="y")\n'
    )
    assert "5.odmowa" not in _reguly(_bieg(tmp_path, {plik: zrodlo}))


def test_spis_katalogow_zle(tmp_path: Path) -> None:
    """Zły fragment: katalog modułu nie jest w spisie albo ma nazwę spoza listy zamkniętej."""
    niewpisany = _bieg(tmp_path / "a", {"moduly/spis.py": "", "moduly/pit/usluga.py": ""})
    spoza_listy = _bieg(tmp_path / "b", {"moduly/spis.py": "", "moduly/kasa/usluga.py": ""})
    assert "5.spis" in _reguly(niewpisany)
    assert "5.spis" in _reguly(spoza_listy)


def test_drzewo_src_eliczydlo_bez_naruszen_granic() -> None:
    """Obecne drzewo `src/eliczydlo` nie łamie granic; każde naruszenie jest w komunikacie."""
    wynik = naruszenia(_KORZEN_PAKIETU)
    assert wynik == (), "\n".join(f"{n.regula} {n.plik}:{n.linia} {n.opis}" for n in wynik)


def test_zamkniete_listy_modulow_sa_zgodne() -> None:
    """Pięć zamkniętych list modułów ma te same nazwy. `przeniesienie` jest tylko w rejestrze operacji."""
    from eliczydlo.operacje.rejestr import PRZEDROSTKI
    from eliczydlo.przepisy.zbior import MODULY as PRZEPISY
    from porownanie.zamkniecie import MODULY as POROWNANIE
    from przyklady.kontrola import MODULY as PRZYKLADY

    assert PRZEDROSTKI - {"przeniesienie"} == PRZEPISY == PRZYKLADY == frozenset(POROWNANIE) == _MODULY_ZAMKNIETE


def test_autouse_fixtury_starego_zakresu_koncza_sie_dla_nowego_testu() -> None:
    """Każda automatyczna fixtura `stare_fikstury` zaczyna się od `if czy_nowy(request.path): return`, więc dla nowego testu kończy się od razu."""

    def automatyczna(dekorator: ast.expr) -> bool:
        return isinstance(dekorator, ast.Call) and any(
            slowo.arg == "autouse" and isinstance(slowo.value, ast.Constant) and slowo.value.value is True
            for slowo in dekorator.keywords
        )

    def straznik(instrukcja: ast.stmt) -> bool:
        return (
            isinstance(instrukcja, ast.If)
            and isinstance(instrukcja.test, ast.Call)
            and isinstance(instrukcja.test.func, ast.Name)
            and instrukcja.test.func.id == "czy_nowy"
            and len(instrukcja.body) == 1
            and isinstance(instrukcja.body[0], ast.Return)
        )

    drzewo = ast.parse((_KATALOG_TESTOW / "stare_fikstury.py").read_text(encoding="utf-8"))
    fixtury = [
        funkcja
        for funkcja in drzewo.body
        if isinstance(funkcja, ast.FunctionDef) and any(automatyczna(d) for d in funkcja.decorator_list)
    ]
    assert fixtury, "stare_fikstury.py nie ma automatycznych fixtur, test nie ma czego sprawdzić"
    assert [f.name for f in fixtury if not any(straznik(s) for s in f.body)] == []
