"""Parytet zapisów: każde polecenie wiersza poleceń, które zapisuje bazę albo pliki,
ma drogę do okna i strony albo jest jawnie CLI-only.

Podpolecenia są zbierane z parsera `main` (podmieniona `ArgumentParser.parse_args`
zwraca parser przed przetworzeniem argumentów, więc parser jest ten sam, który
buduje `main`). Dla każdego liścia przechodzi się dyspozytor `_uruchom` z przestrzenią
nazw tego liścia: warunek, który da się policzyć z argumentów, stałych i przypisań z tej
samej funkcji, wybiera gałąź jak Python; warunek, którego wartości nie da się policzyć
bez uruchomienia kodu, bierze obie gałęzie. Polecenie zapisuje, gdy w jego instrukcjach albo
w funkcji pakietu osiągalnej z nich jest zapis do bazy (transakcja, SQL mutujący) albo pliku.

Polecenie zapisujące ma jedno z trzech:
- drogę do okna: funkcja domenowa, którą wywołuje CLI i która zapisuje, jest też
  wołana przez `klienci/polecenia.py` (albo CLI woła sam adapter),
- wpis w `klienci/tylko_cli.TYLKO_CLI` z powodem,
- wpis w `klienci/tylko_cli.ZNANE_LUKI`. Ta lista może tylko maleć: nowy wpis
  jest wpisem do `_LUKI_Z_PRZEGLADU`, czyli zmianą widoczną w teście.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import inspect
import sys
import textwrap
import types
from dataclasses import dataclass
from functools import cache
from typing import Any
from unittest import mock

from eliczydlo.__main__ import main
from eliczydlo.klienci.tylko_cli import TYLKO_CLI, ZNANE_LUKI
from tests.test_parytet_cli import (
    ADAPTER,
    CLI,
    Klucz,
    _funkcja_pakietu,
    _importy,
    _klucz,
    _obiekty_wywolania,
    _wolane_w_pliku,
    _znacznik_mutacji,
)

MODUL_CLI = "eliczydlo.__main__"
MODUL_ADAPTERA = "eliczydlo.klienci.polecenia"

#: Tło każdego polecenia z bazą: otwarcie bazy z migracjami, kontekst operacji,
#: zapewnienie wpisu podmiotu i ślad środowiska. Zapis z tych funkcji dotyczy
#: każdego polecenia, więc nie czyni żadnego z nich zapisującym, a ich wywołania
#: nie są drogą do okna.
_INFRASTRUKTURA: frozenset[Klucz] = frozenset(
    {
        (MODUL_CLI, "_otworz_baze"),
        (MODUL_CLI, "_kontekst"),
        (MODUL_CLI, "_wymus_potwierdzenie_srodowiska"),
        (MODUL_CLI, "_zapisz_slad_srodowiska_cli"),
        (MODUL_CLI, "_zmiana_srodowiska_cli"),
        ("eliczydlo.uslugi.podmiot", "zapewnij_podmiot"),
        ("eliczydlo.uslugi.ustawienia", "zapisz_srodowisko_jednorazowe"),
    }
)

#: Zapisy bez adaptera, znane przy pisaniu tego testu. Lista może tylko maleć:
#: kolejny wpis wymaga zmiany tutaj i jest widoczny w recenzji.
_LUKI_Z_PRZEGLADU: frozenset[str] = frozenset(
    {
        "ksef dosylka",
        "ksef przypadek",
    }
)

# ---------------------------------------------------------------------
# Parser i liście poleceń
# ---------------------------------------------------------------------


class _Przechwycony(Exception):
    """Sygnał z podmienionego `parse_args`: niesie parser, zanim `main` cokolwiek zrobi."""

    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__()
        self.parser = parser


@cache
def _parser() -> argparse.ArgumentParser:
    def przechwyc(self: argparse.ArgumentParser, args: Any = None, namespace: Any = None) -> Any:
        raise _Przechwycony(self)

    with mock.patch.object(argparse.ArgumentParser, "parse_args", przechwyc):
        try:
            main(["--version"])
        except _Przechwycony as e:
            return e.parser
    raise AssertionError("`main` nie doszedł do `parse_args`")


def _podparser(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    for akcja in parser._actions:
        if isinstance(akcja, argparse._SubParsersAction):
            return akcja
    return None


def _liscie(parser: argparse.ArgumentParser, prefiks: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    podparser = _podparser(parser)
    if podparser is None:
        return [prefiks] if prefiks else []
    wynik: list[tuple[str, ...]] = []
    for nazwa, pod in podparser.choices.items():
        wynik.extend(_liscie(pod, (*prefiks, nazwa)))
    return wynik


def _domyslne(ns: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    for akcja in parser._actions:
        if akcja.dest not in (argparse.SUPPRESS, "help") and not hasattr(ns, akcja.dest):
            setattr(ns, akcja.dest, akcja.default)


def _przestrzen(parser: argparse.ArgumentParser, sciezka: tuple[str, ...]) -> argparse.Namespace:
    """Przestrzeń nazw, jaką parser zostawiłby dla tego liścia: wartości z podpoleceń
    na ścieżce, a reszta na domyślnych wartościach akcji."""
    ns = argparse.Namespace()
    poziom = parser
    _domyslne(ns, poziom)
    for nazwa in sciezka:
        podparser = _podparser(poziom)
        assert podparser is not None, sciezka
        if podparser.dest is not argparse.SUPPRESS:
            setattr(ns, podparser.dest, nazwa)
        poziom = podparser.choices[nazwa]
        _domyslne(ns, poziom)
    return ns


# ---------------------------------------------------------------------
# Dyspozytor `_uruchom` i ewaluacja warunków
# ---------------------------------------------------------------------


class _Niewiadome(Exception):
    """Wyrażenie nie daje się policzyć bez wykonania kodu programu."""


_WOLANE_DOZWOLONE = {"getattr", "hasattr", "isinstance", "len"}
_NIEDOZWOLONE_WEZLY = (
    ast.Lambda,
    ast.NamedExpr,
    ast.comprehension,
    ast.Await,
    ast.Yield,
    ast.YieldFrom,
)


def _przypisane(stmty: list[ast.stmt]) -> set[str]:
    """Nazwy przypisane w instrukcjach (bez `args`, który jest parametrem)."""
    nazwy: set[str] = set()
    for s in stmty:
        for w in ast.walk(s):
            if isinstance(w, ast.Name) and isinstance(w.ctx, ast.Store):
                nazwy.add(w.id)
            elif isinstance(w, ast.ExceptHandler) and w.name:
                nazwy.add(w.name)
    return nazwy - {"args"}


def _wartosc(
    wyrazenie: ast.expr, ns: argparse.Namespace, env: dict[str, Any], lokalne: set[str]
) -> Any:
    """Wartość wyrażenia z `args`, stałych i przypisań z tej samej funkcji.

    Wywołania poza `getattr`/`hasattr`/`isinstance`/`len` są niedozwolone, bo
    dyspozytor w `_uruchom` wykonuje ciała poleceń (zapis, KSeF). Nazwa lokalna,
    której wartości nie policzono, jest niewiadomą."""
    for w in ast.walk(wyrazenie):
        if isinstance(w, ast.Call) and not (
            isinstance(w.func, ast.Name) and w.func.id in _WOLANE_DOZWOLONE
        ):
            raise _Niewiadome
        if isinstance(w, _NIEDOZWOLONE_WEZLY):
            raise _Niewiadome
        if isinstance(w, ast.Name) and w.id in lokalne and w.id not in env:
            raise _Niewiadome
    kod = compile(ast.Expression(wyrazenie), "<dyspozytor>", "eval")
    try:
        return eval(kod, _modul_cli().__dict__, {"args": ns, **env})
    except Exception as e:
        raise _Niewiadome from e


@cache
def _modul_cli() -> types.ModuleType:
    return importlib.import_module(MODUL_CLI)


def _odmowa_stala(powrot: ast.Return) -> bool:
    """Bramka odmowy: `return None` albo stała niezerowa (`return 1`), czyli kod wyjścia, po którym polecenie
    nie idzie dalej. Taka bramka mówi „nie” przy domyślnych argumentach, więc polecenie za nią, które zapisuje
    po potwierdzeniu, musi zostać w analizie. `return 0` nie jest bramką: kończy przepływ tylko w gałęzi wyboru
    podpolecenia (`_wybor_podpolecenia`), a poza nią to bramka podglądu, np. `if not args.zatwierdz`."""
    if powrot.value is None:
        return True
    return isinstance(powrot.value, ast.Constant) and powrot.value.value != 0


def _wybor_podpolecenia(test: ast.expr) -> bool:
    """Warunek wybiera podpolecenie, gdy mówi o selektorze `*polecenie` (np. `args.sme_polecenie == "ustaw"`).
    Bramka podglądu (`if not args.zatwierdz`) takiego selektora nie ma."""
    return any(
        (isinstance(w, ast.Attribute) and w.attr.endswith("polecenie"))
        or (isinstance(w, ast.Name) and w.id.endswith("polecenie"))
        for w in ast.walk(test)
    )


def _zbierz(
    stmty: list[ast.stmt],
    ns: argparse.Namespace,
    env: dict[str, Any],
    lokalne: set[str],
    out: list[ast.stmt],
    nieroz: list[int],
    wybor: bool = True,
) -> bool:
    """Instrukcje, które wykona liść. Zwraca True, gdy przepływ kończy `return`.

    Gałąź z niewiadomym warunkiem jest dodawana w całości (obie), a nazwy z niej
    przestają mieć znane wartości. `nieroz` zbiera linie takich warunków."""
    for s in stmty:
        if isinstance(s, ast.If):
            wyb = _wybor_podpolecenia(s.test)
            try:
                wynik: bool | None = bool(_wartosc(s.test, ns, env, lokalne))
            except _Niewiadome:
                wynik = None
            if wynik is None:
                nieroz.append(s.lineno)
                env_a, env_b = dict(env), dict(env)
                out_a: list[ast.stmt] = []
                out_b: list[ast.stmt] = []
                ta = _zbierz(s.body, ns, env_a, lokalne, out_a, nieroz, wyb)
                tb = _zbierz(s.orelse, ns, env_b, lokalne, out_b, nieroz, wyb)
                out.extend(out_a)
                out.extend(out_b)
                for nazwa in _przypisane([*s.body, *s.orelse]):
                    env.pop(nazwa, None)
                if ta and tb:
                    return True
                continue
            if _zbierz(s.body if wynik else s.orelse, ns, env, lokalne, out, nieroz, wyb):
                return True
        elif isinstance(s, ast.Try):
            for blok in [s.body, *[h.body for h in s.handlers], s.orelse, s.finalbody]:
                _zbierz(blok, ns, env, lokalne, out, nieroz, wybor)
            for nazwa in _przypisane([s]):
                env.pop(nazwa, None)
        elif isinstance(s, ast.With):
            if _zbierz(s.body, ns, env, lokalne, out, nieroz, wybor):
                return True
        elif isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
            out.append(s)
            nazwa = s.targets[0].id
            try:
                env[nazwa] = _wartosc(s.value, ns, env, lokalne)
            except _Niewiadome:
                env.pop(nazwa, None)
        else:
            out.append(s)
            for nazwa in _przypisane([s]):
                env.pop(nazwa, None)
            if isinstance(s, ast.Return) and not _odmowa_stala(s):
                # `return 0` poza gałęzią wyboru podpolecenia to bramka podglądu: nie kończy przepływu.
                zero = isinstance(s.value, ast.Constant) and s.value.value == 0
                if wybor or not zero:
                    return True
    return False


@cache
def _dyspozycja() -> tuple[list[ast.stmt], set[str]]:
    """Dyspozytor: instrukcje `_uruchom` po `args = parser.parse_args(argv)`."""
    drzewo = ast.parse(CLI.read_bytes().decode("utf-8"))
    uruchom = next(
        n for n in drzewo.body if isinstance(n, ast.FunctionDef) and n.name == "_uruchom"
    )
    indeks = next(
        i
        for i, s in enumerate(uruchom.body)
        if isinstance(s, ast.Assign) and ast.unparse(s.value) == "parser.parse_args(argv)"
    )
    ogon = uruchom.body[indeks + 1 :]
    return ogon, _przypisane(ogon)


# ---------------------------------------------------------------------
# Funkcje pakietu: ciała i wywołania
# ---------------------------------------------------------------------


@cache
def _drzewo(funkcja: types.FunctionType) -> ast.FunctionDef | ast.AsyncFunctionDef:
    wezel = ast.parse(textwrap.dedent(inspect.getsource(funkcja))).body[0]
    assert isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef)), funkcja
    return wezel


@cache
def _importy_modulu(nazwa: str) -> dict[str, set[tuple[str, ...]]]:
    modul = importlib.import_module(nazwa)
    return _importy(ast.parse(inspect.getsource(modul)))


def _ewaluowana(funkcja: types.FunctionType) -> bool:
    """Funkcje, które dostają `args` z wiersza poleceń: `__main__` i handlery `*_cli`."""
    modul = funkcja.__module__
    return modul == MODUL_CLI or (modul.startswith("eliczydlo.klienci.") and modul.endswith("_cli"))


def _warstwa_cli(funkcja: types.FunctionType) -> bool:
    modul = funkcja.__module__
    return modul == MODUL_CLI or modul.startswith("eliczydlo.klienci.")


def _cialo(funkcja: types.FunctionType, ns: argparse.Namespace) -> list[ast.stmt]:
    """Instrukcje funkcji, z gałęziami rozstrzygniętymi dla tego liścia, gdy funkcja
    dostaje `args` (dyspozytory i handlery CLI); inaczej całe ciało."""
    wezel = _drzewo(funkcja)
    if _ewaluowana(funkcja) and any(a.arg == "args" for a in wezel.args.args):
        out: list[ast.stmt] = []
        _zbierz(wezel.body, ns, {}, _przypisane(wezel.body), out, [])
        return out
    return wezel.body


def _wywolania(
    stmty: list[ast.stmt], modul: str, przestrzen: dict[str, Any]
) -> list[types.FunctionType]:
    importy = _importy_modulu(modul)
    wynik: list[types.FunctionType] = []
    for s in stmty:
        for w in ast.walk(s):
            if isinstance(w, ast.Call):
                for obiekt in _obiekty_wywolania(w, importy, przestrzen):
                    funkcja = _funkcja_pakietu(obiekt)
                    if funkcja is not None:
                        wynik.append(funkcja)
    return wynik


_ZAPISY_OS = {"replace", "rename", "remove", "unlink", "mkdir", "makedirs", "rmdir", "removedirs"}
_ZAPISY_SHUTIL = {"copy", "copy2", "copyfile", "copytree", "move", "rmtree"}
_ZAPISY_PATH = {"unlink", "mkdir", "touch", "rmdir", "write_bytes", "write_text", "rename"}


def _znacznik_zapisu(drzewo: ast.AST, globalne: dict[str, Any]) -> str | None:
    """Zapis do bazy albo pliku: znacznik `_znacznik_mutacji` (transakcja, SQL, `open` w trybie
    zapisu) i zapis przez katalog, którego tamten nie zna (`os.replace`, `shutil.copy`,
    `Path.write_bytes`). Bez tego PDF zapisany atomowo przez `os.replace` wyglądałby na odczyt.
    `globalne` to przestrzeń nazw, w której ciało się wykonuje: SQL z nazwanej stałej modułowej
    rozstrzyga się tylko tam."""
    znacznik = _znacznik_mutacji(drzewo, globalne)
    if znacznik is not None:
        return znacznik
    for w in ast.walk(drzewo):
        if not (isinstance(w, ast.Call) and isinstance(w.func, ast.Attribute)):
            continue
        nazwa = w.func.attr
        odbiorca = w.func.value
        if isinstance(odbiorca, ast.Name) and odbiorca.id == "os" and nazwa in _ZAPISY_OS:
            return f"os.{nazwa}"
        if isinstance(odbiorca, ast.Name) and odbiorca.id == "shutil" and nazwa in _ZAPISY_SHUTIL:
            return f"shutil.{nazwa}"
        if nazwa in _ZAPISY_PATH:
            return nazwa
        if nazwa == "replace" and len(w.args) == 1:
            return "Path.replace"
    return None


def _zapisuje_bezposrednio(stmty: list[ast.stmt], globalne: dict[str, Any]) -> bool:
    return any(
        _znacznik_zapisu(ast.Module(body=[s], type_ignores=[]), globalne) is not None
        for s in stmty
    )


def _zapisuje(
    stmty: list[ast.stmt],
    modul: str,
    przestrzen: dict[str, Any],
    ns: argparse.Namespace,
) -> bool:
    """Czy te instrukcje zapisują, same albo przez funkcje pakietu osiągalne z nich."""
    if _zapisuje_bezposrednio(stmty, przestrzen):
        return True
    widziane: set[Klucz] = set()
    kolejka = _wywolania(stmty, modul, przestrzen)
    while kolejka:
        funkcja = kolejka.pop()
        klucz = _klucz(funkcja)
        if klucz in widziane or klucz in _INFRASTRUKTURA:
            continue
        widziane.add(klucz)
        cialo = _cialo(funkcja, ns)
        if _zapisuje_bezposrednio(cialo, funkcja.__globals__):
            return True
        kolejka.extend(_wywolania(cialo, funkcja.__module__, funkcja.__globals__))
    return False


def _droga_z_cli(
    stmty: list[ast.stmt], ns: argparse.Namespace
) -> dict[Klucz, types.FunctionType]:
    """Funkcje domenowe, do których prowadzi polecenie: wywołania z instrukcji liścia,
    a przez funkcje warstwy CLI (`__main__`, `klienci/*`) rozwijane dalej. Funkcje
    domenowe nie są rozwijane: to one są porównywane z adapterem."""
    wynik: dict[Klucz, types.FunctionType] = {}
    kolejka = _wywolania(stmty, MODUL_CLI, _modul_cli().__dict__)
    while kolejka:
        funkcja = kolejka.pop()
        klucz = _klucz(funkcja)
        if klucz in wynik or klucz in _INFRASTRUKTURA:
            continue
        wynik[klucz] = funkcja
        if _warstwa_cli(funkcja):
            kolejka.extend(_wywolania(_cialo(funkcja, ns), funkcja.__module__, funkcja.__globals__))
    return wynik


@dataclass(frozen=True)
class _Lisc:
    sciezka: str
    zapisuje: bool
    pokryty: bool
    nieroz: int


@cache
def _adapter_wola() -> frozenset[Klucz]:
    return frozenset(_wolane_w_pliku(ADAPTER))


def _klasyfikuj(sciezka: tuple[str, ...]) -> _Lisc:
    parser = _parser()
    ns = _przestrzen(parser, sciezka)
    stmty, lokalne = _dyspozycja()
    out: list[ast.stmt] = []
    nieroz: list[int] = []
    _zbierz(stmty, ns, {}, lokalne, out, nieroz)
    zapisuje = _zapisuje(out, MODUL_CLI, _modul_cli().__dict__, ns)
    pokryty = False
    if zapisuje:
        for klucz, funkcja in _droga_z_cli(out, ns).items():
            if not _zapisuje(_cialo(funkcja, ns), funkcja.__module__, funkcja.__globals__, ns):
                continue
            if klucz in _adapter_wola() or funkcja.__module__ == MODUL_ADAPTERA:
                pokryty = True
                break
    return _Lisc(" ".join(sciezka), zapisuje, pokryty, len(nieroz))


@cache
def _analiza() -> dict[str, _Lisc]:
    return {
        " ".join(s): _klasyfikuj(s) for s in _liscie(_parser())
    }


def _zapisy_bez_adaptera() -> set[str]:
    return {n for n, w in _analiza().items() if w.zapisuje and not w.pokryty}


# ---------------------------------------------------------------------
# Testy
# ---------------------------------------------------------------------


def _wszystkie_parsery(parser: argparse.ArgumentParser) -> list[argparse.ArgumentParser]:
    wynik = [parser]
    for akcja in parser._actions:
        if isinstance(akcja, argparse._SubParsersAction):
            for podparser in akcja.choices.values():
                wynik.extend(_wszystkie_parsery(podparser))
    return wynik


def test_pomoc_wszystkich_polecen_sie_formatuje():
    """Pojedynczy `%` w tekście help psuje pomoc argparse: format_help rzuca ValueError albo
    wypisuje cudzy napis zamiast procentu. Tekst z procentem ma wyjść dosłownie."""
    pomoce = {p.prog: " ".join(p.format_help().split()) for p in _wszystkie_parsery(_parser())}
    assert "20% rocznie" in pomoce["eliczydlo ksiegi amortyzacja stawka"]
    assert "0,5 % od całej kwoty" in pomoce["eliczydlo czynnosci-cywilnoprawne zapisz"]


def test_parser_daje_liscie_z_glownej_drogi():
    """Zbieranie liści idzie z tego samego parsera co `main`: znane polecenia są na liście,
    a liczba liści jest duża, bo parser ma setki podpoleceń."""
    analiza = _analiza()
    assert len(analiza) > 300, len(analiza)
    for znane in ("kpir zamknij", "kpir status", "ksiegi konto zasiej", "backup zrzut"):
        assert znane in analiza, znane


def test_analiza_rozroznia_zapis_od_odczytu():
    """Kotwice: znane zapisy są widziane jako zapisy, znane odczyty nie."""
    analiza = _analiza()
    assert analiza["kpir zamknij"].zapisuje
    assert analiza["backup integralnosc"].zapisuje
    assert analiza["kpir eksportuj ksiega"].zapisuje
    assert not analiza["kpir status"].zapisuje
    assert not analiza["diagnostyka stan"].zapisuje
    assert not analiza["srodki-trwale lista"].zapisuje


def test_liscie_sme_ustaw_nie_wola_wydruku_informacji():
    """Gałąź `sme ustaw` kończy się `return 0` przed bezwarunkowym wydrukiem informacji SME (zapis pliku). Gdyby
    `return 0` nie kończył przepływu, analiza liścia wciągnęłaby wydruk z cudzej gałęzi, a jego zapis wystarczyłby do
    pokrycia. Wartości liczone ręcznie z przypisania `sme_polecenie == "ustaw"`."""
    ns = _przestrzen(_parser(), ("sme", "ustaw"))
    funkcja = _modul_cli().__dict__["_polecenie_sme"]
    wolane = {
        w.func.attr
        for s in _cialo(funkcja, ns)
        for w in ast.walk(s)
        if isinstance(w, ast.Call) and isinstance(w.func, ast.Attribute)
    }
    assert "zapisz_zwolnienie_sme" in wolane
    assert "wydruk_informacji_sme" not in wolane


def test_import_historii_fa3_zapisuje_mimo_bramki_podgladu():
    """`import-historii fa3` bez `--zatwierdz` wraca `return 0` z bramki podglądu, a zapis (`zatwierdz_faktury_fa3`)
    stoi za nią. Bramka nie wybiera podpolecenia, więc nie kończy przepływu i zapis zostaje w analizie. Bez tej
    poprawki liść wyglądał na odczyt, a `zatwierdz_faktury_fa3` nie trafiał do wołanych."""
    ns = _przestrzen(_parser(), ("import-historii", "fa3"))
    funkcja = _modul_cli().__dict__["_polecenie_import_historii_fa3"]
    wolane = {
        w.func.attr
        for s in _cialo(funkcja, ns)
        for w in ast.walk(s)
        if isinstance(w, ast.Call) and isinstance(w.func, ast.Attribute)
    }
    assert "zatwierdz_faktury_fa3" in wolane
    assert _analiza()["import-historii fa3"].zapisuje


def test_kazdy_zapis_bez_adaptera_ma_wpis():
    """Zapis bez adaptera musi być albo w rejestrze CLI-only z powodem, albo na liście znanych luk."""
    brak = sorted(_zapisy_bez_adaptera() - set(TYLKO_CLI) - set(ZNANE_LUKI))
    assert not brak, (
        f"Polecenia zapisujące bazę albo pliki, bez adaptera w `klienci/polecenia.py` "
        f"i bez wpisu w `klienci/tylko_cli.py` ({len(brak)}):\n  " + "\n  ".join(brak)
    )


def test_tylko_cli_dotyczy_zapisu_bez_adaptera():
    """Wpis `TYLKO_CLI` musi istnieć w parserze, zapisywać i nie mieć adaptera; inaczej jest zbędny albo zmyślony."""
    analiza = _analiza()
    for polecenie, powod in TYLKO_CLI.items():
        assert polecenie in analiza, f"`TYLKO_CLI` wskazuje nieistniejące polecenie: {polecenie}"
        assert analiza[polecenie].zapisuje, f"`TYLKO_CLI` wskazuje polecenie, które nie zapisuje: {polecenie}"
        assert not analiza[polecenie].pokryty, (
            f"`TYLKO_CLI` wskazuje polecenie, które ma adapter: {polecenie}; wpis usuń"
        )
        assert powod.strip(), polecenie


def test_znane_luki_tylko_zmniejszaja_sie():
    """Luka zniknęła (adapter powstał) albo wpis nie jest zapisem bez adaptera: wpis ma zniknąć.
    Nowa luka nie pojawi się tu sama: musi być też w `_LUKI_Z_PRZEGLADU`."""
    analiza = _analiza()
    nowe = sorted(set(ZNANE_LUKI) - _LUKI_Z_PRZEGLADU)
    assert not nowe, f"`ZNANE_LUKI` ma wpisy spoza przeglądu, lista tylko maleje: {nowe}"
    for polecenie, opis in ZNANE_LUKI.items():
        assert polecenie in analiza, f"`ZNANE_LUKI` wskazuje nieistniejące polecenie: {polecenie}"
        assert analiza[polecenie].zapisuje and not analiza[polecenie].pokryty, (
            f"luka `{polecenie}` zniknęła (adapter albo brak zapisu); usuń wpis z `ZNANE_LUKI`"
        )
        assert opis.strip(), polecenie


def test_rejestry_sie_nie_nakladaja():
    assert not set(TYLKO_CLI) & set(ZNANE_LUKI)


def test_infrastruktura_wskazuje_istniejace_funkcje():
    """Wpis w `_INFRASTRUKTURA`, który nie wskazuje funkcji, po cichu nic nie wyłącza."""
    for modul, nazwa in _INFRASTRUKTURA:
        assert callable(getattr(importlib.import_module(modul), nazwa, None)), (modul, nazwa)
