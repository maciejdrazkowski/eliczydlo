"""Test architektury — reguły zależności między modułami (1-7 i dalsze),
sprawdzone WYŁĄCZNIE analizą AST importów (i, dla reguł 4 i 6,
wywołań/literałów SQL) w plikach źródłowych. Reguły 1-7 nie importują
ani nie uruchamiają żadnego modułu produkcyjnego — to jest analiza
statyczna tekstu źródłowego, nie testowanie zachowania w runtime.

REGUŁA 8 JEST WYJĄTKIEM OD TEGO ZDANIA i dlatego
stoi na końcu pliku, w osobnej sekcji: sprawdza, że brama toru KPiR
mieszka w WARSTWIE USŁUG, a nie w dyspozytorze wiersza poleceń — a tego
nie da się zobaczyć w tekście źródłowym. Napis `wymagaj_kpir(cfg)` w
pliku dowodzi tylko tego, że ktoś go napisał; dowodem jest ODMOWA
wywołania na konfiguracji spółki i BRAK WIERSZA w bazie po odmowie.
Dlatego reguła 8 zakłada podmiot procedurą startu, woła prawdziwe
funkcje i czyta bazę SELECT-em.

`eliczydlo/gui/` jeszcze nie istnieje. Reguły 1 i 3
dotyczące `gui/**` mają wtedy ZBIÓR PLIKÓW PUSTY — pętle po pustym
zbiorze kończą się sukcesem (PASS), nie pominięciem (`skip` jest
zakazany — AGENTS.md). Gdy katalog powstanie, te same
testy zaczną go faktycznie sprawdzać, bez żadnej zmiany w tym pliku.

Reguła 1 do była pusta (`assert True`) — tabela  traktowała
„gui może importować domenę" jako stwierdzenie kierunku zależności, nie
ograniczenie. Slot dostał teraz treść, której da się bronić: klienci (GUI
i CLI) mutują bazę WYŁĄCZNIE przez `uslugi/`. Sam import modułu domenowego
nadal wolno robić — GUI potrzebuje z nich typów i funkcji odczytowych —
zabronione jest wywołanie funkcji MUTUJĄCEJ. Ograniczenie odwrotnego
kierunku zależności sprawdza reguła 2.

Reguła 4 dotyczy WYŁĄCZNIE ZAPISU: `jpk` i `rejestr_vat` WOLNO im
CZYTAĆ z `kpir` (kierunek `jpk -> kpir` do odczytu jest zamierzony wg
założeń projektu — `jpk.uzgodnienie` czyta kolumnę 9 KPIR). Test NIE
zabrania importu `eliczydlo.kpir` w ogóle — zabrania wyłącznie:
(a) wywołań atrybutu, którego nazwa zaczyna się od `zaksieguj_` albo
`zapisz_`, na obiekcie zaimportowanym z `eliczydlo.kpir` (dowolny
alias — `import ... as X`, `from ... import Y as X` czy bez aliasu),
(b) literałów tekstowych (także wewnątrz f-stringów) zawierających
`INSERT INTO kpir_wpis`, `UPDATE kpir_wpis` albo `DELETE FROM kpir_wpis`.
Test NIE odróżnia funkcji faktycznie piszących od czysto odczytowych o
takiej samej nazwie w innym module — to jest świadomy kompromis
mechanicznej, uczciwej reguły, nie próba semantycznej analizy przepływu
danych.

Reguły 5 i 6 promują na test dwa twierdzenia z dokumentacji modułów,
które wcześniej nie były niczym egzekwowane. Obie są napisane na poziomie
KIERUNKU, nie dzisiejszej listy plików: reguła 5 zabrania `ksef/**`
sięgania w głąb `kpir`/`jpk` (dowolnym importem), nie wylicza, co
`ksef/**` WOLNO importować — dodanie nowej, legalnej zależności do
wspólnej warstwy fundamentowej (`core`, `dokumenty`) nie ma prawa
tej reguły poczerwienić. Reguła 6 zabrania `bank/**` literału SQL
piszącego do `faktura_sprzedazy`/`faktura_zakupu`, tym samym
mechanizmem co reguła 4 dla `kpir_wpis` — nie zabrania niczego innego
w module `bank`.

Reguła 7 domyka drugą połowę tego samego
problemu co reguła 2: `core/__init__.py` twierdzi "zero zależności
domenowych", ale tylko kierunek gui->domena (reguła 2) miał test —
kierunek core->domena nie miał żadnego. Zbiór pakietów zakazanych dla
`core/**` (`_pakiety_domenowe`) jest wyliczony Z DRZEWA KATALOGÓW w
chwili uruchomienia testu, nie wpisany jako lista nazw — nowy pakiet
domenowy staje się zakazany automatycznie."""

from __future__ import annotations

import ast
import dataclasses
import functools
import hashlib
import inspect
import re
import sqlite3
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

import pytest

from eliczydlo.bledy import KonfiguracjaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import pcc, pit36_xml, rejestr_regul
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wspolnik as podatki_wspolnik
from eliczydlo.podatki.deklaracja import WynikMiesiaca
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk_kr_pd as uslugi_jpk_kr_pd
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.podatki.pit36_xml import AdresPolski
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import pozyczka_wspolnika as uslugi_pozyczka
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.core.transakcja import transakcja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

SRC_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = SRC_ROOT / "eliczydlo"
GUI_ROOT = PACKAGE_ROOT / "gui"
KLIENCI_ROOT = PACKAGE_ROOT / "klienci"
USLUGI_ROOT = PACKAGE_ROOT / "uslugi"
KONTA_ROOT = PACKAGE_ROOT / "konta"
KSEF_ROOT = PACKAGE_ROOT / "ksef"
BANK_ROOT = PACKAGE_ROOT / "bank"
CORE_ROOT = PACKAGE_ROOT / "core"

_WZORZEC_ZAPISU_KPIR = re.compile(r"^(zaksieguj_|zapisz_)")
#: Zapis do `kpir_wpis` w literale SQL: `INSERT [OR ...] INTO`, `REPLACE INTO`, `UPDATE [OR ...]`,
#: `DELETE FROM`. Wyrażenie znosi dowolne białe znaki (także nowe wiersze w literale) i klauzulę
#: `OR IGNORE`/`OR REPLACE`, które zwykły napis `INSERT INTO kpir_wpis` gubił.
_LITERALY_ZAPISU_SQL = (
    re.compile(r"INSERT\s+(OR\s+\w+\s+)?INTO\s+kpir_wpis", re.IGNORECASE),
    re.compile(r"REPLACE\s+INTO\s+kpir_wpis", re.IGNORECASE),
    re.compile(r"UPDATE\s+(OR\s+\w+\s+)?kpir_wpis", re.IGNORECASE),
    re.compile(r"DELETE\s+FROM\s+kpir_wpis", re.IGNORECASE),
)


def _wszystkie_pliki_py(katalog: Path) -> list[Path]:
    if not katalog.is_dir():
        return []
    return sorted(katalog.rglob("*.py"))


def _parsuj(sciezka: Path) -> ast.Module:
    return ast.parse(sciezka.read_text(encoding="utf-8"), filename=str(sciezka))


def _importuje_gui(drzewo: ast.Module) -> bool:
    """Wykrywa `import eliczydlo.gui[...]`, `import eliczydlo.gui[...]
    as X` oraz `from eliczydlo[.gui[...]] import gui/cokolwiek`."""
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "eliczydlo.gui" or alias.name.startswith("eliczydlo.gui."):
                    return True
        elif isinstance(node, ast.ImportFrom):
            modul = node.module or ""
            if modul == "eliczydlo.gui" or modul.startswith("eliczydlo.gui."):
                return True
            if modul == "eliczydlo":
                for alias in node.names:
                    if alias.name == "gui":
                        return True
    return False


def _aliasy_z_kpir(drzewo: ast.Module) -> set[str]:
    """Zbiera nazwy lokalne (aliasy), pod którymi coś z `eliczydlo.kpir`
    jest widoczne w module — niezależnie od formy importu."""
    aliasy: set[str] = set()
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "eliczydlo.kpir" or alias.name.startswith("eliczydlo.kpir."):
                    nazwa_lokalna = alias.asname or alias.name.split(".")[0]
                    aliasy.add(nazwa_lokalna)
        elif isinstance(node, ast.ImportFrom):
            modul = node.module or ""
            if modul == "eliczydlo.kpir" or modul.startswith("eliczydlo.kpir."):
                for alias in node.names:
                    aliasy.add(alias.asname or alias.name)
            elif modul == "eliczydlo":
                for alias in node.names:
                    if alias.name == "kpir":
                        aliasy.add(alias.asname or alias.name)
    return aliasy


def _nazwy_z_kpir(drzewo: ast.Module) -> dict[str, str]:
    """Nazwa lokalna → nazwa w `eliczydlo.kpir` dla `from eliczydlo.kpir... import X [as Y]`."""
    nazwy: dict[str, str] = {}
    for node in ast.walk(drzewo):
        if isinstance(node, ast.ImportFrom):
            modul = node.module or ""
            if modul == "eliczydlo.kpir" or modul.startswith("eliczydlo.kpir."):
                for alias in node.names:
                    nazwy[alias.asname or alias.name] = alias.name
    return nazwy


def _mutatory_kpir() -> set[str]:
    """Nazwy funkcji z `eliczydlo.kpir`, które MUTUJĄ bazę albo piszą plik: ten sam znacznik
    co reguła 1 (`_funkcje_mutujace`), a nie przedrostek nazwy."""
    return {
        nazwa
        for modul, nazwa in _funkcje_mutujace()
        if modul == "eliczydlo.kpir" or modul.startswith("eliczydlo.kpir.")
    }


def _jest_zapisem_kpir(nazwa: str, mutatory: set[str]) -> bool:
    return bool(_WZORZEC_ZAPISU_KPIR.match(nazwa)) or nazwa in mutatory


def _wywolania_zapisu_do_kpir(
    drzewo: ast.Module, aliasy_kpir: set[str], mutatory: set[str]
) -> list[str]:
    """Wywołania funkcji zapisujących z `eliczydlo.kpir`: przez alias modułu (`alias.f(...)`)
    albo przez nazwę zaimportowaną wprost (`f(...)`, także `import f as g`)."""
    naruszenia: list[str] = []
    if not aliasy_kpir:
        return naruszenia
    nazwy_kpir = _nazwy_z_kpir(drzewo)
    for node in ast.walk(drzewo):
        if not isinstance(node, ast.Call):
            continue
        cel = node.func
        if (
            isinstance(cel, ast.Attribute)
            and isinstance(cel.value, ast.Name)
            and cel.value.id in aliasy_kpir
            and _jest_zapisem_kpir(cel.attr, mutatory)
        ):
            naruszenia.append(
                f"linia {node.lineno}: wywołanie {cel.value.id}.{cel.attr}(...) "
                "— funkcja zapisująca z eliczydlo.kpir"
            )
        elif (
            isinstance(cel, ast.Name)
            and cel.id in nazwy_kpir
            and _jest_zapisem_kpir(nazwy_kpir[cel.id], mutatory)
        ):
            naruszenia.append(
                f"linia {node.lineno}: wywołanie {cel.id}(...) "
                f"(z eliczydlo.kpir jako {nazwy_kpir[cel.id]}) — funkcja zapisująca z eliczydlo.kpir"
            )
    return naruszenia


def _stale_tekstowe(drzewo: ast.Module) -> list[str]:
    """Wszystkie literały tekstowe modułu — zwykłe stringi ORAZ części
    stałe f-stringów (`ast.JoinedStr` -> `ast.Constant` potomkowie)."""
    teksty: list[str] = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            teksty.append(node.value)
    return teksty


def _literaly_zapisu_sql(drzewo: ast.Module) -> list[str]:
    naruszenia = []
    for tekst in _stale_tekstowe(drzewo):
        for wzorzec in _LITERALY_ZAPISU_SQL:
            if wzorzec.search(tekst):
                naruszenia.append(f"literał SQL zawiera {wzorzec.pattern!r}")
    return naruszenia


#: Wywołania mutacji z pominięciem `uslugi/`, których jeszcze nie
# przeniesiono. Zbiór jest PUSTY — cały dług został
#: spłacony. Zostaje jako zapadka: reguła 1 niżej wywala
#: się i na nowym naruszeniu, i na nieaktualnym wpisie, więc lista nie
#: może po cichu urosnąć ani skłamać.
_DLUG_MUTACJE_POZA_USLUGAMI: set[tuple[str, str]] = set()


def _otwiera_transakcje(funkcja: ast.AST) -> bool:
    for node in ast.walk(funkcja):
        if not isinstance(node, ast.With):
            continue
        for pozycja in node.items:
            wyrazenie = pozycja.context_expr
            if not isinstance(wyrazenie, ast.Call):
                continue
            cel = wyrazenie.func
            nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
            if nazwa == "transakcja":
                return True
    return False


#: Metody, których wywołanie oznacza wytworzenie pliku na dysku —
#: sygnał obok `_otwiera_transakcje`. `Path.write_bytes`/`write_text` to
#: JEDYNE dwa sposoby, którymi generatory JPK (i pozostałe moduły
#: produkujące dokumenty) faktycznie zapisują plik — sprawdzone wprost
#: (`grep -rn "write_bytes(\|write_text(" eliczydlo/`): poza
#: `uslugi/`/`gui/` trafienia są wyłącznie w `jpk/pkpir.py`, `jpk/st.py`,
#: `jpk/v7m.py` (ten ostatni już objęty przez `transakcja`),
#: `faktury/wystaw.py` (też już w `transakcja`), `ksef/pull.py` (prywatna
#: funkcja modułowa, wołana wyłącznie wewnątrz tego samego pliku — żaden
#: import z klienta jej nie rozwiąże) i `__main__.py` (funkcja
#: zdefiniowana w tym samym pliku, co klient — z tego samego powodu
#: niewykrywalna jako "wywołanie z zewnątrz"). Rozszerzenie nie psuje więc
#: żadnego dzisiejszego przypadku; łapie dokładnie klasę luki znalezioną
#: w `jpk.pkpir.generuj`/`jpk.st.generuj` (żadne z nich nie dotyka bazy).
_METODY_ZAPISU_PLIKU = frozenset({"write_bytes", "write_text"})


def _zapisuje_plik(funkcja: ast.AST) -> bool:
    """Wykrywa `<cokolwiek>.write_bytes` / `<cokolwiek>.write_text`
    gdziekolwiek w ciele funkcji — WŁĄCZNIE z zagnieżdżonymi domknięciami
    (ten sam wzorzec zapisu przez `po_zatwierdzeniu`, patrz
    `jpk.v7m.generuj`), bo `ast.walk` schodzi też do zagnieżdżonych
    `FunctionDef`/`Lambda`.

    Dokument, który faktycznie idzie do urzędu skarbowego (JPK_PKPiR,
    JPK_ST), potrafi powstać BEZ dotknięcia bazy — `_otwiera_transakcje`
    sam z siebie takiej funkcji nie widzi. To jest drugi, niezależny
    sygnał "ta funkcja ma nieodwracalny skutek na zewnątrz programu",
    obok mutacji bazy."""
    for node in ast.walk(funkcja):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _METODY_ZAPISU_PLIKU
        ):
            return True
    return False


def _funkcje_mutujace() -> set[tuple[str, str]]:
    """Funkcje domenowe, które MUTUJĄ bazę ALBO wytwarzają plik na dysku
    — czyli te, które otwierają blok `core.transakcja.transakcja`, LUB
    wołają `Path.write_bytes`/`write_text`.

    Mutacja bazy nie jest heurystyką po nazwie (jak w regule 4), tylko
    dokładnym znacznikiem: po warstwa domenowa nie commituje
    sama, więc każda mutacja MUSI przejść przez ten blok. Wytworzenie
    pliku dla adresata zewnętrznego (urzędu skarbowego) jest DRUGIM,
    równie nieodwracalnym skutkiem — i może zajść bez jednego wiersza w
    bazie (patrz `_zapisuje_plik` wyżej), więc sama transakcja go nie
    łapie. Funkcja, która nie robi ani jednego, ani drugiego, niczego
    trwale nie zmienia poza programem."""
    znalezione: set[tuple[str, str]] = set()
    for sciezka in _wszystkie_pliki_py(PACKAGE_ROOT):
        if (
            GUI_ROOT in sciezka.parents
            or KLIENCI_ROOT in sciezka.parents
            or USLUGI_ROOT in sciezka.parents
        ):
            continue
        if sciezka.name == "transakcja.py":
            continue
        modul = ".".join(sciezka.relative_to(SRC_ROOT).with_suffix("").parts)
        for node in _parsuj(sciezka).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                _otwiera_transakcje(node) or _zapisuje_plik(node)
            ):
                znalezione.add((modul, node.name))
    return znalezione


#: Literały SQL zapisu do tabel domeny. `dziennik_zdarzen` pominięty celowo: każdą operację kończy
#: zapis dziennika w tej samej transakcji, więc jego wykluczenie nie otwiera nowego wejścia do danych.
_METODY_SQL = frozenset({"execute", "executemany", "executescript"})
_ZAPIS_SQL_DOMENY = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|DELETE\s+FROM|UPDATE\s+(?:OR\s+\w+\s+)?)"
    r"\s*(?!dziennik_zdarzen\b)\w+",
    re.IGNORECASE,
)


def _tryb_zapisu(wezel: ast.Call, pozycja: int) -> bool:
    """Tryb `w`/`a`/`x` z argumentu na `pozycja` albo z `mode=`. Brak trybu to odczyt."""
    if len(wezel.args) > pozycja:
        tryb: ast.expr | None = wezel.args[pozycja]
    else:
        tryb = next((k.value for k in wezel.keywords if k.arg == "mode"), None)
    return isinstance(tryb, ast.Constant) and isinstance(tryb.value, str) and tryb.value[:1] in ("w", "a", "x")


def _zapisuje_plik_szeroko(funkcja: ast.AST) -> bool:
    """Zapis trwały w ciele funkcji, szerzej niż `_zapisuje_plik`: `<x>.open(tryb)` w/a/x (`Path.open`),
    wbudowane `open(sciezka, tryb)` (tryb na drugiej pozycji), `os.replace` oraz literał SQL zapisu
    do tabeli domeny podany do `execute`/`executemany`/`executescript`. Sam `_zapisuje_plik` nie
    widział trzech pierwszych, a zapis SQL bez `transakcja` zatwierdza się od razu (`isolation_level=None`)."""
    if _zapisuje_plik(funkcja):
        return True
    for node in ast.walk(funkcja):
        if not isinstance(node, ast.Call):
            continue
        cel = node.func
        if isinstance(cel, ast.Attribute) and cel.attr == "open" and _tryb_zapisu(node, 0):
            return True
        if isinstance(cel, ast.Name) and cel.id == "open" and _tryb_zapisu(node, 1):
            return True
        if (
            isinstance(cel, ast.Attribute)
            and cel.attr == "replace"
            and isinstance(cel.value, ast.Name)
            and cel.value.id == "os"
        ):
            return True
        if isinstance(cel, ast.Attribute) and cel.attr in _METODY_SQL and node.args:
            for czesc in ast.walk(node.args[0]):
                if (
                    isinstance(czesc, ast.Constant)
                    and isinstance(czesc.value, str)
                    and _ZAPIS_SQL_DOMENY.search(czesc.value)
                ):
                    return True
    return False


def _otwiera_operacje_lub_transakcje(funkcja: ast.AST) -> bool:
    """`with transakcja(...)` albo `with operacja(...)`: `operacja` otwiera transakcję, więc jest
    tym samym znacznikiem mutacji."""
    if _otwiera_transakcje(funkcja):
        return True
    for node in ast.walk(funkcja):
        if not isinstance(node, ast.With):
            continue
        for pozycja in node.items:
            wyrazenie = pozycja.context_expr
            if isinstance(wyrazenie, ast.Call):
                cel = wyrazenie.func
                nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
                if nazwa == "operacja":
                    return True
    return False


def _domknij_mutujace(
    moduly: dict[str, ast.Module], znalezione: set[tuple[str, str]]
) -> set[tuple[str, str]]:
    """Domknięcie przechodnie: funkcja jest mutująca, gdy woła funkcję mutującą (przez import
    albo z tego samego modułu), także gdy ta z kolei woła kolejną. Bez tego zapis schowany za
    jedną warstwą pomocniczą byłby niewidoczny dla reguły. Wywołania liczone są raz, przed
    pętlą, bo domknięcie chodzi po zbiorach, a nie po drzewie AST."""
    wywolania: dict[tuple[str, str], tuple[set[str], set[str]]] = {}
    for modul, drzewo in moduly.items():
        mapa = _mapa_importow(drzewo)
        lokalne = {w.name for w in drzewo.body if isinstance(w, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for wezel in drzewo.body:
            if not isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            cele = {cel for _, cel in _cele_wywolan(wezel, mapa)}
            lokalne_wolane = {
                node.func.id
                for node in ast.walk(wezel)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in lokalne
            }
            wywolania[(modul, wezel.name)] = (cele, lokalne_wolane)
    wynik = set(znalezione)
    zmieniono = True
    while zmieniono:
        zmieniono = False
        for (modul, nazwa), (cele, lokalne_wolane) in wywolania.items():
            if (modul, nazwa) in wynik:
                continue
            if any(tuple(cel.rpartition(".")[::2]) in wynik for cel in cele) or any(
                (modul, n) in wynik for n in lokalne_wolane
            ):
                wynik.add((modul, nazwa))
                zmieniono = True
    return wynik


@functools.lru_cache(maxsize=None)
def _funkcje_mutujace_szeroko(z_uslugami: bool) -> set[tuple[str, str]]:
    """Zbiór mutacji dla reguły 1 (`z_uslugami=False`: domena bez `uslugi/`) i dla reguły 14
    (`True`: także `uslugi/`). Rozszerza `_funkcje_mutujace` o `_zapisuje_plik_szeroko` i o
    domknięcie przechodnie. `_funkcje_mutujace` zostaje bez zmian dla klasyfikatora pokrycia
    strony i dla reguły 4: ich zbiór ma osobne skutki (mapa pokrycia, `_mutatory_kpir`), które
    wymagają osobnego przeglądu."""
    moduly: dict[str, ast.Module] = {}
    for sciezka in _wszystkie_pliki_py(PACKAGE_ROOT):
        if GUI_ROOT in sciezka.parents or KLIENCI_ROOT in sciezka.parents:
            continue
        # `konta/` pisze do `web.db` (konta, sesje, tokeny, dziennik logowań), osobnego pliku,
        # a nie do bazy księgowej. Funkcje strony, które go wołają, nie mutują księgi, więc
        # zapis do `web.db` nie może ich zaliczać do mutatorów domeny (reguły 1 i 14).
        if KONTA_ROOT in sciezka.parents:
            continue
        if USLUGI_ROOT in sciezka.parents and not z_uslugami:
            continue
        if sciezka.name == "transakcja.py":
            continue
        modul = ".".join(sciezka.relative_to(SRC_ROOT).with_suffix("").parts)
        moduly[modul] = _parsuj(sciezka)
    znalezione = {
        (modul, wezel.name)
        for modul, drzewo in moduly.items()
        for wezel in drzewo.body
        if isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef))
        and (
            _otwiera_operacje_lub_transakcje(wezel)
            or _zapisuje_plik_szeroko(wezel)
        )
    }
    return _domknij_mutujace(moduly, znalezione)


def _nazwa_pelna(wezel: ast.AST) -> str:
    """`a.b.c` dla łańcucha `Attribute` o głowie `Name`; pusty napis, gdy głową
    jest coś innego (np. wynik wywołania)."""
    czesci: list[str] = []
    while isinstance(wezel, ast.Attribute):
        czesci.append(wezel.attr)
        wezel = wezel.value
    if not isinstance(wezel, ast.Name):
        return ""
    czesci.append(wezel.id)
    return ".".join(reversed(czesci))


def _wywolania_mutacji(sciezka: Path, mutujace: set[tuple[str, str]]) -> set[str]:
    """Odwołania do funkcji mutujących w jednym pliku klienckim.

    Odwołaniem jest każde użycie nazwy funkcji w kontekście odczytu, nie tylko
    wywołanie: okno podaje funkcję jako wartość (`wyslij(watek, id, f)`), a
    operacja wykonuje się tak samo. Łańcuch `a.b.c.f` rozwiązuje się przez
    alias modułu albo przez pełną nazwę z `import a.b.c` bez aliasu.

    Rozwiązuje moduł odbiorcy z importów (`from M import f`, `from M
    import f as g`, `import M as X` + `X.f`). Odwołania, których
    modułu NIE DA SIĘ rozwiązać statycznie, są POMIJANE — reguła woli
    przepuścić naruszenie niż zgłosić fałszywe. Bez tego `dziennik.zapisz`
    (nazwa `zapisz` występuje też w `podatki.wplaty`) byłby raportowany
    jako mutacja, którą nie jest."""
    drzewo = _parsuj(sciezka)
    moduly = {modul for modul, _ in mutujace}
    bezposrednie: dict[str, str] = {}
    modulowe: dict[str, str] = {}
    for node in ast.walk(drzewo):
        if isinstance(node, ast.ImportFrom):
            modul = node.module or ""
            for alias in node.names:
                if (modul, alias.name) in mutujace:
                    bezposrednie[alias.asname or alias.name] = f"{modul}.{alias.name}"
                elif f"{modul}.{alias.name}" in moduly:
                    modulowe[alias.asname or alias.name] = f"{modul}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in moduly:
                    modulowe[alias.asname or alias.name] = alias.name

    naruszenia: set[str] = set()
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in bezposrednie:
            naruszenia.add(bezposrednie[node.id])
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            pelna = _nazwa_pelna(node)
            glowa, _, reszta = pelna.partition(".")
            if glowa in modulowe:
                pelna = f"{modulowe[glowa]}.{reszta}"
            modul, _, nazwa = pelna.rpartition(".")
            if (modul, nazwa) in mutujace:
                naruszenia.add(pelna)
    return naruszenia


def test_regula_1_klienci_mutuja_baze_wylacznie_przez_uslugi():
    """Reguła 1 (`klienci/**`
    Obecnie): GUI, CLI i wspólne adaptery `klienci/` nie
    wołają wprost funkcji, które MUTUJĄ bazę ALBO WYTWARZAJĄ PLIK dla
    odbiorcy zewnętrznego — obie drogi idą przez `uslugi/`.

    Rozszerzenie o zapis pliku jest odpowiedzią na lukę znalezioną w
    `jpk.pkpir.generuj`/`jpk.st.generuj`: żadne z nich nie dotyka bazy
    (piszą wyłącznie XML na dysk), więc oryginalna reguła — złapana
    wyłącznie na bloku `transakcja` — była na nie ślepa. Plik JPK idący
    do urzędu skarbowego jest tak samo nieodwracalnym skutkiem jak wiersz
    w bazie; klient, który generuje go z pominięciem `uslugi/`, zostawia
    dokument bez ŚLADU w dzienniku zdarzeń — patrz `_zapisuje_plik` i
    `_funkcje_mutujace` wyżej.

    Powód nie jest estetyczny. `uslugi/` jest miejscem, gdzie operacja
    dostaje jedną transakcję, eksport audytowy i (docelowo) kopertę
    kontekstu. Mutacja (albo zapis pliku) wywołana z pominięciem tej
    warstwy omija je wszystkie — i robi to po cichu, bo działa.

    Reguła jest ZAPADKĄ: `_DLUG_MUTACJE_POZA_USLUGAMI` wylicza to, co
    zostało do przeniesienia. Nowe naruszenie wywala test; usunięcie
    starego też — wtedy trzeba wykreślić je z listy. Lista nigdy nie
    rośnie.

    MUTACJA-DOWOD: dopisz do `klienci/sesja.py`
    `from eliczydlo.kpir.model import zaksieguj_przychod` i wywołanie tej
    funkcji — ten test wskazuje `klienci/sesja.py`, pozostałe milczą."""
    mutujace = _funkcje_mutujace_szeroko(False)
    assert mutujace, (
        "Nie znaleziono ANI JEDNEJ funkcji mutującej — znaczniki "
        "(`with transakcja`/`operacja`, zapis pliku, `os.replace`, SQL zapisu) "
        "przestały działać i reguła jest ślepa."
    )

    klienci = [
        *_wszystkie_pliki_py(GUI_ROOT),
        *_wszystkie_pliki_py(KLIENCI_ROOT),
        PACKAGE_ROOT / "__main__.py",
    ]
    biezace = {
        (sciezka.relative_to(SRC_ROOT).as_posix(), funkcja)
        for sciezka in klienci
        for funkcja in _wywolania_mutacji(sciezka, mutujace)
    }

    nowe = biezace - _DLUG_MUTACJE_POZA_USLUGAMI
    assert not nowe, (
        "Nowe mutacje bazy wołane z pominięciem `uslugi/`:\n  "
        + "\n  ".join(f"{p} -> {f}" for p, f in sorted(nowe))
        + "\nPrzenieś je do `eliczydlo/uslugi/`, tam gdzie mieszka "
        "transakcja i eksport audytowy."
    )

    naprawione = _DLUG_MUTACJE_POZA_USLUGAMI - biezace
    assert not naprawione, (
        "Te naruszenia już nie istnieją — wykreśl je z "
        "`_DLUG_MUTACJE_POZA_USLUGAMI`, żeby zapadka się zacisnęła:\n  "
        + "\n  ".join(f"{p} -> {f}" for p, f in sorted(naprawione))
    )


_MUTUJACE_TESTOWE: set[tuple[str, str]] = {("eliczydlo.kpir.model", "zaksieguj_przychod")}


def test_wywolania_mutacji_widzi_funkcje_podana_bez_wywolania(tmp_path):
    """Okno podaje operację jako wartość (`kontekst.wyslij(watek, id, f)`), bez wywołania w tym
    miejscu. Stary kod patrzył tylko na `ast.Call`, więc taka mutacja była niewidoczna. Dwa
    sposoby odwołania do tej samej funkcji (przez alias modułu i przez `from ... import ... as`)
    dają jeden wpis w zbiorze."""
    plik = tmp_path / "ekran.py"
    plik.write_text(
        "from eliczydlo.kpir import model as kpir_model\n"
        "from eliczydlo.kpir.model import zaksieguj_przychod as przychod\n"
        "\n"
        "def ekran(kontekst, watek):\n"
        "    kontekst.wyslij(watek, 'POL', kpir_model.zaksieguj_przychod)\n"
        "    kontekst.wyslij(watek, 'POL', przychod)\n",
        encoding="utf-8",
    )
    assert _wywolania_mutacji(plik, _MUTUJACE_TESTOWE) == {"eliczydlo.kpir.model.zaksieguj_przychod"}


def test_wywolania_mutacji_rozwiazuje_import_bez_aliasu(tmp_path):
    """`import eliczydlo.kpir.model` bez aliasu wiąże nazwę `eliczydlo`. Wywołanie przez pełną
    ścieżkę `eliczydlo.kpir.model.zaksieguj_przychod(conn)` to mutacja, której stary kod nie
    rozpoznawał, bo jego `cel.value` musiał być `Name`, a tu jest łańcuchem `Attribute`."""
    plik = tmp_path / "klient.py"
    plik.write_text(
        "import eliczydlo.kpir.model\n"
        "\n"
        "def ekran(conn):\n"
        "    eliczydlo.kpir.model.zaksieguj_przychod(conn)\n",
        encoding="utf-8",
    )
    assert _wywolania_mutacji(plik, _MUTUJACE_TESTOWE) == {"eliczydlo.kpir.model.zaksieguj_przychod"}


def test_wywolania_mutacji_nie_zglasza_funkcji_odczytowej(tmp_path):
    """Strażnik nadgorliwości: odwołanie przez alias do funkcji spoza zbioru mutujących
    (`czytaj_wpisy`, tylko odczyt) nie jest naruszeniem, także gdy występuje bez wywołania."""
    plik = tmp_path / "klient.py"
    plik.write_text(
        "from eliczydlo.kpir import model as kpir_model\n"
        "\n"
        "def ekran(conn):\n"
        "    filtr = kpir_model.czytaj_wpisy\n"
        "    return filtr(conn)\n",
        encoding="utf-8",
    )
    assert _wywolania_mutacji(plik, _MUTUJACE_TESTOWE) == set()


@pytest.mark.parametrize(
    ("zrodlo", "zapis"),
    [
        ("def f(p):\n    with p.open('w', encoding='utf-8') as f:\n        f.write('x')\n", True),
        ("def f(p):\n    with open(p, mode='xb') as f:\n        f.write(b'x')\n", True),
        ("def f(a, b):\n    os.replace(a, b)\n", True),
        ("def f(conn):\n    conn.execute('UPDATE rachunek_bankowy SET domyslny = 0')\n", True),
        ("def f(p):\n    return p.open('r').read()\n", False),
        ("def f(p):\n    return open('a.txt').read()\n", False),
        ("def f(conn):\n    conn.execute('INSERT INTO dziennik_zdarzen (operacja) VALUES (?)', ('x',))\n", False),
        (
            "def f(conn):\n    '''Opis: UPDATE rachunek_bankowy SET domyslny = 0.'''\n"
            "    return conn.execute('SELECT 1 FROM rachunek_bankowy').fetchone()\n",
            False,
        ),
    ],
)
def test_zapis_pliku_szeroki_rozpoznaje_zapis_i_pomija_odczyt(zrodlo, zapis):
    """Cztery zapisy (`Path.open("w")`, `open(.., "xb")`, `os.replace`, `UPDATE .. SET` w `execute`)
    rozpoznane; cztery odczyty i zapis do `dziennik_zdarzen` (pomijany celowo) nie."""
    assert _zapisuje_plik_szeroko(ast.parse(zrodlo).body[0]) is zapis


def test_regula_1_zbior_pomija_web_db_i_zawiera_domene():
    """Regresja: `konta/` pisze do `web.db` strony (konta, sesje, tokeny, dziennik logowań), osobnego
    pliku, a nie do bazy księgowej. Funkcje strony, które go wołają (`web.operacje.jednorazowo`,
    `web.akcje.uruchom`, `web.auth.konto.zaloz`), nie mogą trafić do zbioru reguł 1 i 14. Prawdziwa
    mutacja domenowa (`bank.rachunki.ustaw_domyslny_rachunek`) musi w nim zostać, bo inaczej zbiór
    byłby pusty przez błąd i reguły milczałyby."""
    for zbior in (_funkcje_mutujace_szeroko(False), _funkcje_mutujace_szeroko(True)):
        assert ("eliczydlo.web.operacje", "jednorazowo") not in zbior
        assert ("eliczydlo.web.akcje", "uruchom") not in zbior
        assert ("eliczydlo.web.auth.konto", "zaloz") not in zbior
        assert ("eliczydlo.bank.rachunki", "ustaw_domyslny_rachunek") in zbior


def test_regula_1_zbior_widzi_trzy_zapisy_z_recenzji():
    """Zapisy wskazane w recenzji, sprawdzone `grep`em, nie funkcją testowaną:
    `bank/eksport.py:48` (`sciezka.open("w")` w `eksportuj_wyciagi`), `core/backup.py:190`
    (`os.replace` w `zrob_snapshot`), `bank/rachunki.py:343-344` (`UPDATE rachunek_bankowy SET`
    w `ustaw_domyslny_rachunek`, poza `transakcja`, czyli zatwierdzany od razu)."""
    mutujace = _funkcje_mutujace_szeroko(False)
    assert {
        ("eliczydlo.bank.eksport", "eksportuj_wyciagi"),
        ("eliczydlo.core.backup", "zrob_snapshot"),
        ("eliczydlo.bank.rachunki", "ustaw_domyslny_rachunek"),
    } <= mutujace


def test_domkniecie_przechodnie_przenosi_zapis_przez_import_i_nazwe_lokalna():
    """`pomost` woła `zapisz` przez `from ... import ... as z` (cel importowany), a `glebiej`
    woła `pomost` (nazwa lokalna). Oba są mutujące przechodnio. `obojetna` woła tylko
    nierozwiązaną nazwę `czytaj`, więc zostaje poza zbiorem."""
    moduly = {
        "pakiet.zapis": ast.parse(
            "def zapisz(p):\n    with open(p, 'w') as f:\n        f.write('x')\n\n\n"
            "def czytaj(p):\n    return p\n"
        ),
        "pakiet.posrednik": ast.parse(
            "from pakiet.zapis import zapisz as z\n\n\n"
            "def pomost(p):\n    z(p)\n\n\n"
            "def glebiej(p):\n    return pomost(p)\n\n\n"
            "def obojetna(p):\n    return czytaj(p)\n"
        ),
    }
    wynik = _domknij_mutujace(moduly, {("pakiet.zapis", "zapisz")})
    assert wynik == {
        ("pakiet.zapis", "zapisz"),
        ("pakiet.posrednik", "pomost"),
        ("pakiet.posrednik", "glebiej"),
    }


def test_regula_2_zaden_modul_domenowy_nie_importuje_gui():
    """Reguła 2: żaden plik `eliczydlo/**` POZA `eliczydlo/gui/**` nie
    importuje `eliczydlo.gui` — kierunek zależności jest jednostronny
    (gui -> domena, nigdy odwrotnie)."""
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(PACKAGE_ROOT):
        if GUI_ROOT in sciezka.parents:
            continue
        if _importuje_gui(_parsuj(sciezka)):
            naruszenia.append(str(sciezka.relative_to(SRC_ROOT)))

    assert not naruszenia, (
        "Moduły domenowe importujące eliczydlo.gui (kierunek zależności "
        f"odwrócony): {naruszenia}"
    )


#: Pakiety klientów (powłok) — domena nie ma prawa ich importować.
#: `proxy` to osobny proces wyjścia workera, nie domena. `mcp` to serwer
#: MCP na stdio (`eliczydlo mcp`): kolejny konsument adapterów
#: `klienci/polecenia.py`, nie domena.
_PAKIETY_KLIENTOW = ("klienci", "web", "worker", "konta", "proxy", "mcp")


def _importowane_moduly(drzewo: ast.Module) -> set[str]:
    """Pełne nazwy modułów z `import X` i `from X import y` (także `X.y`,
    bo `from eliczydlo import klienci` importuje pakiet `klienci`)."""
    moduly: set[str] = set()
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            moduly.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            moduly.add(node.module)
            moduly.update(f"{node.module}.{alias.name}" for alias in node.names)
    return moduly


def _naruszenia_kierunku_klientow(korzen: Path) -> list[str]:
    """Pliki domeny pod `korzen` (wszystko poza `gui/`, pakietami klientów
    i `__main__.py`) importujące któryś z `_PAKIETY_KLIENTOW`."""
    klienci = {korzen / nazwa for nazwa in ("gui", *_PAKIETY_KLIENTOW)}
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(korzen):
        if sciezka == korzen / "__main__.py" or any(k in sciezka.parents for k in klienci):
            continue
        for modul in sorted(_importowane_moduly(_parsuj(sciezka))):
            if any(
                modul == f"eliczydlo.{p}" or modul.startswith(f"eliczydlo.{p}.")
                for p in _PAKIETY_KLIENTOW
            ):
                naruszenia.append(f"{sciezka.relative_to(korzen).as_posix()} -> {modul}")
    return naruszenia


def test_regula_2_domena_nie_importuje_klientow():
    """Reguła 2, druga połowa: moduły domenowe nie
    importują `klienci`, `web`, `worker` ani `konta` — tak jak nie
    importują `gui`. Adaptery i sesja bazy są warstwą powłok; domena
    zależna od nich wołałaby swoich klientów.

    MUTACJA-DOWOD: dopisz `from eliczydlo.klienci import sesja` do
    `uslugi/pulpit.py` — ten test wskazuje plik, reguły 1, 3 i 10 milczą."""
    naruszenia = _naruszenia_kierunku_klientow(PACKAGE_ROOT)
    assert not naruszenia, (
        "Domena importuje pakiety klientów (kierunek zależności odwrócony):\n  "
        + "\n  ".join(naruszenia)
    )


#: Jedyny plik w `klienci/**`, któremu wolno importować `decimal`: kodek
#: łącza zdalnego przenosi kwoty jako napisy (`str(Decimal)`, `Decimal(napis)`,
#: `isinstance`) i niczego nie liczy. Wyjątek jest imienny, nie wzorcem:
#: `test_regula_3_wyjatek_kodeka_*` pilnuje, że nie obejmuje żadnego innego
#: pliku, i że sam kodek nie wykonuje działań na kwotach.
KODEK_ZDALNY = "klienci/zdalne_kodek.py"


#: Moduł `podatki.stawki` oddaje stawki roku. Okno i strona mogą z niego wziąć wyłącznie
#: `czy_dostepne` (czy rok ma stawki); każdy inny import to dostęp do stawek poza domeną.
_STAWKI_GUI_DOZWOLONE = frozenset({"czy_dostepne"})


def _jest_modulem_stawek(nazwa: str) -> bool:
    return nazwa == "eliczydlo.podatki.stawki" or nazwa.startswith("eliczydlo.podatki.stawki.")


def _naruszenia_3(korzen: Path) -> list[str]:
    naruszenia = []
    for sciezka in [*_wszystkie_pliki_py(korzen / "gui"), *_wszystkie_pliki_py(korzen / "klienci")]:
        drzewo = _drzewo_runtime(_parsuj(sciezka))
        kodek = sciezka.relative_to(korzen).as_posix() == KODEK_ZDALNY
        for node in ast.walk(drzewo):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if not kodek and (alias.name == "decimal" or alias.name.startswith("decimal.")):
                        naruszenia.append(f"{sciezka.relative_to(korzen.parent)}: import decimal")
                    if _jest_modulem_stawek(alias.name) or alias.name.startswith("eliczydlo.podatki.stawki_"):
                        naruszenia.append(
                            f"{sciezka.relative_to(korzen.parent)}: import {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom):
                modul = node.module or ""
                if modul == "decimal" and not kodek:
                    naruszenia.append(f"{sciezka.relative_to(korzen.parent)}: from decimal import ...")
                if modul.startswith("eliczydlo.podatki.stawki_"):
                    naruszenia.append(f"{sciezka.relative_to(korzen.parent)}: from {modul} import ...")
                if _jest_modulem_stawek(modul):
                    for alias in node.names:
                        if alias.name not in _STAWKI_GUI_DOZWOLONE:
                            naruszenia.append(
                                f"{sciezka.relative_to(korzen.parent)}: from {modul} import {alias.name}"
                            )
                if modul == "eliczydlo.podatki":
                    for alias in node.names:
                        if alias.name.startswith("stawki_") or alias.name == "stawki":
                            naruszenia.append(
                                f"{sciezka.relative_to(korzen.parent)}: from eliczydlo.podatki import {alias.name}"
                            )
    return naruszenia


def test_regula_3_gui_nie_importuje_decimal_ani_stawek_podatkowych():
    """Reguła 3: `gui/**` nie importuje `decimal` ani
    `eliczydlo.podatki.stawki_*` ani `eliczydlo.podatki.stawki` (poza `czy_dostepne`) — każdy `Decimal` i każda stawka
    podatkowa mają pochodzić z domeny (GUI podaje/odbiera
    napisy albo gotowe struktury, nigdy nie liczy samo). Katalog `gui/`
    jeszcze nie istnieje (+) — pętla po pustym zbiorze plików
    kończy się sukcesem, nie pominięciem.

    Obecnie reguła obejmuje też `klienci/**` (adaptery
    wspólne dla okna i strony). MUTACJA-DOWOD: dopisz `import decimal`
    do `klienci/sesja.py` — ten test wskazuje plik, pozostałe milczą.

    Reguła pilnuje importów WYKONYWANYCH: `from decimal import Decimal`
    pod `if TYPE_CHECKING:` (same adnotacje strict w
    `klienci/polecenia.py`) w czasie działania nie istnieje, więc nie daje
    czym liczyć i jest pomijany (`_drzewo_runtime`, jak w regule 11).
    MUTACJA-DOWOD tej granicy: przenieś ten import spod `TYPE_CHECKING`
    na poziom modułu — test wskazuje `klienci/polecenia.py`.

    Jedyny wyjątek to `KODEK_ZDALNY` (imienny); jego granice pilnują
    `test_regula_3_wyjatek_kodeka_*`."""
    naruszenia = _naruszenia_3(PACKAGE_ROOT)
    assert not naruszenia, (
        f"gui/** albo klienci/** importuje decimal albo stawki podatkowe: {naruszenia}"
    )


_IMPORT_DECIMAL = "from decimal import Decimal\n"


@pytest.mark.parametrize(
    "plik",
    [
        "klienci/inny.py",
        "klienci/zdalne.py",
        "klienci/podkatalog/zdalne_kodek.py",
        "gui/zdalne_kodek.py",
        "gui/klienci/zdalne_kodek.py",
    ],
)
def test_regula_3_wyjatek_kodeka_nie_obejmuje_zadnego_innego_pliku(tmp_path, plik):
    """MUTACJA-DOWOD: wyjątek rozszerzony na cały `klienci/` (albo na każdy
    plik o nazwie `zdalne_kodek.py`) czerwieni ten test."""
    naruszenia = _naruszenia_3(_drzewo_tymczasowe(tmp_path, {plik: _IMPORT_DECIMAL}))
    assert len(naruszenia) == 1, naruszenia


def test_regula_3_wyjatek_kodeka_obejmuje_tylko_import_decimal(tmp_path):
    korzen = _drzewo_tymczasowe(tmp_path, {KODEK_ZDALNY: _IMPORT_DECIMAL + "import decimal\n"})
    assert _naruszenia_3(korzen) == []
    stawki = _drzewo_tymczasowe(
        tmp_path / "stawki",
        {KODEK_ZDALNY: _IMPORT_DECIMAL + "from eliczydlo.podatki.stawki_pit import X\n"},
    )
    assert len(_naruszenia_3(stawki)) == 1


#: Metody `Decimal`, które liczą albo zaokrąglają; kodek nie ma prawa żadnej woła.
_METODY_LICZACE = {
    "quantize", "normalize", "to_integral", "to_integral_value", "to_integral_exact", "scaleb",
    "sqrt", "fma", "ln", "log10", "exp", "logb", "next_plus", "next_minus", "next_toward",
    "remainder_near", "copy_abs", "copy_negate", "copy_sign", "adjusted", "rotate", "shift",
}
_FUNKCJE_LICZACE = {"float", "round", "sum", "abs", "pow", "divmod", "min", "max"}


def _dzialania_na_kwotach(zrodlo: str) -> list[str]:
    """Wszystko, co w module jest rachunkiem: operatory arytmetyczne i
    bitowe, `+=`, minus jednoargumentowy (`not` to logika, a literał jak indeks `[-1]` nie dotyczy kwot), metody `Decimal` liczące i
    zaokrąglające, `float`, `round`, `sum`. Adnotacje są pomijane (`str | None`
    to nie rachunek)."""

    class _BezAdnotacji(ast.NodeTransformer):
        def visit_arg(self, node: ast.arg) -> ast.AST:
            node.annotation = None
            return node

        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
            node.returns = None
            self.generic_visit(node)
            return node

        def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
            node.annotation = ast.Constant(value=None)
            self.generic_visit(node)
            return node

    drzewo = _BezAdnotacji().visit(ast.parse(zrodlo))
    znalezione = []
    for node in ast.walk(drzewo):
        if isinstance(node, (ast.BinOp, ast.AugAssign)):
            znalezione.append(f"linia {node.lineno}: operator {type(node.op).__name__}")
        elif (
            isinstance(node, ast.UnaryOp)
            and not isinstance(node.op, ast.Not)
            and not isinstance(node.operand, ast.Constant)
        ):
            znalezione.append(f"linia {node.lineno}: operator jednoargumentowy {type(node.op).__name__}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in _METODY_LICZACE:
                znalezione.append(f"linia {node.lineno}: .{node.func.attr}()")
            if isinstance(node.func, ast.Name) and node.func.id in _FUNKCJE_LICZACE:
                znalezione.append(f"linia {node.lineno}: {node.func.id}()")
    return znalezione


def test_regula_3_kodek_zdalny_nie_liczy_na_kwotach():
    """Wyjątek od reguły 3 jest uzasadniony tylko wtedy, gdy kodek wyłącznie
    przenosi kwoty: `str(Decimal)`, `Decimal(napis)`, `isinstance`."""
    zrodlo = (PACKAGE_ROOT / KODEK_ZDALNY).read_text(encoding="utf-8")
    assert "Decimal" in zrodlo  # skan nie jest ślepy
    assert _dzialania_na_kwotach(zrodlo) == []


@pytest.mark.parametrize(
    "zrodlo",
    [
        "x = Decimal('1') + 1\n",
        "x = a * b\n",
        "x = -a\n",
        "x += 1\n",
        "x = a.quantize(b)\n",
        "x = float(a)\n",
        "x = round(a)\n",
        "x = sum(a)\n",
        "x = a % 2\n",
    ],
)
def test_regula_3_skan_rachunku_w_kodeku_widzi_dzialania(zrodlo):
    assert _dzialania_na_kwotach(zrodlo)


def test_regula_3_skan_rachunku_w_kodeku_pomija_adnotacje():
    zrodlo = "def f(a: str | None) -> int | None:\n    x: int | None = None\n    return str(a)\n"
    assert _dzialania_na_kwotach(zrodlo) == []


#: Wbudowane `sum(...)` w `gui/**` i `klienci/**` liczą kwoty tylko w domenie (`kpir.model.wartosc_spisu`).
#: Tu wpisane są te, które liczą WIERSZE (osoby, ekrany, kafelki), nie kwoty: plik -> ile wywołań.
#: Zmiana liczby wymaga zmiany tej listy, więc nie rośnie po cichu.
_SUMY_LICZACE_WIERSZE: dict[str, int] = {
    "gui/okno_glowne.py": 1,
    "gui/screens/deklaracje_place.py": 2,
    "gui/screens/kartoteka_placowa.py": 1,
    "gui/screens/lista_plac.py": 2,
    "gui/screens/profile_podatkowe.py": 1,
    "gui/screens/profile_ubezpieczeniowe.py": 3,
    "gui/screens/rachunki_bankowe.py": 1,
}


def _naruszenia_sumy(korzen: Path) -> list[str]:
    naruszenia = []
    for sciezka in [*_wszystkie_pliki_py(korzen / "gui"), *_wszystkie_pliki_py(korzen / "klienci")]:
        wzgledna = sciezka.relative_to(korzen).as_posix()
        linie = [
            node.lineno
            for node in ast.walk(_parsuj(sciezka))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sum"
        ]
        oczekiwane = _SUMY_LICZACE_WIERSZE.get(wzgledna, 0)
        if len(linie) != oczekiwane:
            naruszenia.append(
                f"{wzgledna}: {len(linie)} wywołań sum() (dozwolone {oczekiwane}), linie {linie}"
            )
    return naruszenia


def test_regula_3_suma_kwot_jest_tylko_w_domenie():
    """Reguła 3, sumy: `gui/**` i `klienci/**` nie sumują kwot same. Wartość spisu
    z natury bierze okno z `klienci.formularze_remanentu.zbierz_spis`, a ta z
    `kpir.model.wartosc_spisu`. Lista `_SUMY_LICZACE_WIERSZE` musi wskazywać istniejące pliki."""
    naruszenia = _naruszenia_sumy(PACKAGE_ROOT)
    assert not naruszenia, "suma poza domeną albo zmieniona liczba sum liczących wiersze:\n  " + "\n  ".join(
        naruszenia
    )
    martwe = [k for k in _SUMY_LICZACE_WIERSZE if not (PACKAGE_ROOT / k).is_file()]
    assert not martwe, f"martwe wpisy w _SUMY_LICZACE_WIERSZE: {martwe}"


@pytest.mark.parametrize(
    "plik, tresc",
    [
        ("gui/screens/x.py", "def f(pozycje):\n    return sum(p.wartosc for p in pozycje)\n"),
        ("klienci/y.py", "def f(p):\n    return sum((x.wartosc for x in p), 0)\n"),
    ],
)
def test_regula_3_suma_kwot_poza_domena_czerwieni(tmp_path, plik, tresc):
    """MUTACJA-DOWOD: `sum` kwot w oknie albo adapterze wskazuje plik."""
    naruszenia = _naruszenia_sumy(_drzewo_tymczasowe(tmp_path, {plik: tresc}))
    assert len(naruszenia) == 1, naruszenia


@pytest.mark.parametrize(
    "tresc",
    [
        "from eliczydlo.podatki.stawki import pobierz_modul_stawek\n",
        "from eliczydlo.podatki import stawki\n",
        "import eliczydlo.podatki.stawki\n",
        "import eliczydlo.podatki.stawki as s\n",
        "from eliczydlo.podatki.stawki import czy_dostepne, pobierz_modul_stawek\n",
    ],
)
def test_regula_3_gui_nie_czyta_stawek_poza_czy_dostepne(tmp_path, tresc):
    """MUTACJA-DOWOD: `stawki.pobierz_modul_stawek(rok)` w `gui/` albo `klienci/` (także bez
    przedrostka `stawki_`) wskazuje import."""
    naruszenia = _naruszenia_3(_drzewo_tymczasowe(tmp_path, {"gui/screens/x.py": tresc}))
    assert len(naruszenia) == 1, naruszenia


def test_regula_3_czy_dostepne_z_stawek_jest_dozwolone(tmp_path):
    korzen = _drzewo_tymczasowe(
        tmp_path, {"gui/screens/x.py": "from eliczydlo.podatki.stawki import czy_dostepne\n"}
    )
    assert _naruszenia_3(korzen) == []


def test_regula_4_jpk_i_rejestr_vat_nie_pisza_do_kpir():
    """Reguła 4: `jpk` i `rejestr_vat` mogą CZYTAĆ z `kpir` (kierunek
    `jpk -> kpir` do odczytu jest zamierzony — `jpk.uzgodnienie` czyta
    kolumnę 9 KPIR), ale nie wolno im WOŁAĆ funkcji zapisujących
    (`zaksieguj_*`, `zapisz_*` z `eliczydlo.kpir`) ani zawierać
    literałów `INSERT INTO kpir_wpis` / `UPDATE kpir_wpis` /
    `DELETE FROM kpir_wpis`. Test NIE zabrania importu `eliczydlo.kpir`
    jako takiego — tylko tych dwóch mechanicznych sygnałów zapisu."""
    naruszenia = []
    mutatory = _mutatory_kpir()
    for katalog_nazwa in ("jpk", "rejestr_vat"):
        for sciezka in _wszystkie_pliki_py(PACKAGE_ROOT / katalog_nazwa):
            drzewo = _parsuj(sciezka)
            wzgledna = sciezka.relative_to(SRC_ROOT)

            aliasy_kpir = _aliasy_z_kpir(drzewo)
            for opis in _wywolania_zapisu_do_kpir(drzewo, aliasy_kpir, mutatory):
                naruszenia.append(f"{wzgledna}: {opis}")

            for opis in _literaly_zapisu_sql(drzewo):
                naruszenia.append(f"{wzgledna}: {opis}")

    assert not naruszenia, f"jpk/rejestr_vat piszą do kpir: {naruszenia}"


def _naruszenia_reguly_4(zrodlo: str, mutatory: set[str]) -> list[str]:
    drzewo = ast.parse(zrodlo)
    aliasy = _aliasy_z_kpir(drzewo)
    return _wywolania_zapisu_do_kpir(drzewo, aliasy, mutatory) + _literaly_zapisu_sql(drzewo)


@pytest.mark.parametrize(
    "zrodlo, mutatory",
    [
        # import funkcji po nazwie i wywołanie bez aliasu modułu (wcześniej przechodziło)
        ("from eliczydlo.kpir.model import zamknij_miesiac\nzamknij_miesiac(conn)\n", {"zamknij_miesiac"}),
        # import z `as`: wołana jest nazwa lokalna, funkcja nazywa się inaczej
        ("from eliczydlo.kpir.model import zamknij_miesiac as zm\nzm(conn)\n", {"zamknij_miesiac"}),
        # mutator bez przedrostka zaksieguj_/zapisz_, wołany przez alias modułu
        ("from eliczydlo import kpir\nkpir.usun_regule(conn)\n", {"usun_regule"}),
        # zapis w literale z klauzulą OR i białymi znakami
        ("conn.execute('INSERT OR IGNORE INTO kpir_wpis (id) VALUES (1)')\n", set()),
        ("conn.execute('UPDATE   kpir_wpis SET lp = 1')\n", set()),
        ("conn.execute('INSERT\\n  OR REPLACE\\n INTO kpir_wpis VALUES (1)')\n", set()),
        ("conn.execute('REPLACE INTO kpir_wpis VALUES (1)')\n", set()),
    ],
)
def test_regula_4_wykrywa_zapis_bez_przedrostka_i_w_literale_sql(zrodlo, mutatory):
    """Detektor reguły 4 łapie to, co przechodziło po poprzedniej wersji: funkcję z
    `eliczydlo.kpir` wołaną po nazwie (także przez `as`), mutator bez przedrostka i
    SQL z `OR ...` lub nietypowymi odstępami."""
    assert _naruszenia_reguly_4(zrodlo, mutatory), zrodlo


def test_regula_4_nie_zgłasza_czytania_kpir():
    zrodlo = (
        "from eliczydlo.kpir import model as kpir_model\n"
        "kpir_model.czy_remanent_istnieje(conn, 2026, 'poczatkowy')\n"
        "conn.execute('SELECT * FROM kpir_wpis WHERE rok = ?', (2026,))\n"
    )
    assert _naruszenia_reguly_4(zrodlo, {"zamknij_miesiac"}) == []


@pytest.mark.parametrize(
    "tekst",
    [
        "INSERT INTO faktura_zakupu (id) VALUES (1)",
        "INSERT OR IGNORE INTO faktura_sprzedazy (id) VALUES (1)",
        "UPDATE\n   OR ROLLBACK faktura_zakupu SET netto = 1",
        "DELETE   FROM faktura_sprzedazy",
    ],
)
def test_regula_6_detektor_widzi_zapis_faktury_w_wariancie_sql(tekst):
    """Detektor reguły 6 (`bank/**`) łapie zapis do faktur także z klauzulą `OR ...`
    i nietypowymi odstępami; zwykły napis `INSERT INTO faktura_` tego nie robił."""
    assert any(wzorzec.search(tekst) for wzorzec in _LITERALY_ZAPISU_FAKTUR)


#: Moduły, których import z `ksef/**` łamie kierunek zależności
#: (`ksef/__init__.py` deklaruje: KSeF -> KPIR, nigdy odwrotnie).
#: Celowo NIE jest to lista dozwolonych zależności (`core`, `dokumenty`,
#: ...) — taka lista czerwieniałaby na każdej legalnej nowej zależności
#: do wspólnej warstwy fundamentowej. Tylko te dwa kierunki są zakazane.
_MODULY_ZAKAZANE_W_KSEF = ("eliczydlo.kpir", "eliczydlo.jpk")


def _importuje_ktorykolwiek(drzewo: ast.Module, moduly_zakazane: tuple[str, ...]) -> list[str]:
    """Wykrywa import dowolnego modułu z `moduly_zakazane` (dopasowanie
    po pełnej nazwie ALBO po jego podmodule) w dowolnej formie: `import
    X`, `import X.Y as A`, `from X import Y`, `from X.Y import Z`, oraz
    `from eliczydlo import <segment>` gdy `eliczydlo.<segment>` jest
    jednym z zakazanych."""
    trafienia: list[str] = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for zakazany in moduly_zakazane:
                    if alias.name == zakazany or alias.name.startswith(f"{zakazany}."):
                        trafienia.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            modul = node.module or ""
            for zakazany in moduly_zakazane:
                if modul == zakazany or modul.startswith(f"{zakazany}."):
                    trafienia.append(modul)
                elif modul == "eliczydlo":
                    for alias in node.names:
                        if f"eliczydlo.{alias.name}" == zakazany:
                            trafienia.append(f"eliczydlo.{alias.name}")
    return trafienia


def test_regula_5_ksef_nie_zalezy_od_kpir_ani_jpk():
    """Reguła 5: `ksef/**` nie importuje
    `eliczydlo.kpir` ani `eliczydlo.jpk`, w żadnej formie i pod
    żadnym aliasem — kierunek zależności jest jednostronny (KSeF ->
    KPIR, przez `uslugi/`), nigdy odwrotnie.

    `ksef/__init__.py` twierdził wcześniej "zależy WYŁĄCZNIE od core" —
    dosłownie fałszywe (`ksef/dosylka.py`, `ksef/pull.py`,
    `ksef/rozstrzygnij.py` importują `eliczydlo.dokumenty`, kolejną
    wspólną warstwę fundamentową bez własnych zależności domenowych,
    tak samo używaną przez `kpir/srodki_trwale.py` i
    `faktury/wystaw.py`). Ta reguła świadomie NIE odtwarza dzisiejszej
    listy importów `ksef/**` — zabrania wyłącznie kierunku, który by
    złamał deklarowaną własność modułu: sięgnięcia w głąb `kpir` albo
    `jpk`. Nowa, legalna zależność do `core`/`dokumenty`/czegokolwiek
    innego nie ma prawa tego testu poczerwienić."""
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(KSEF_ROOT):
        for trafienie in _importuje_ktorykolwiek(_parsuj(sciezka), _MODULY_ZAKAZANE_W_KSEF):
            naruszenia.append(f"{sciezka.relative_to(SRC_ROOT)}: import {trafienie}")

    assert not naruszenia, (
        "ksef/** importuje kpir/jpk wprost — kierunek zależności odwrócony "
        f"(ksef/__init__.py deklaruje KSeF -> KPIR, nigdy odwrotnie): {naruszenia}"
    )


#: Literały SQL piszące do tabel faktur — mechanizm bliźniaczy do
#: `_LITERALY_ZAPISU_SQL` reguły 4, dla innego modułu i innych tabel. Ten sam kształt
#: wyrażenia: dowolne białe znaki i klauzula `OR ...` (`INSERT OR IGNORE INTO`).
_LITERALY_ZAPISU_FAKTUR = (
    re.compile(r"INSERT\s+(OR\s+\w+\s+)?INTO\s+faktura_(sprzedazy|zakupu)", re.IGNORECASE),
    re.compile(r"REPLACE\s+INTO\s+faktura_(sprzedazy|zakupu)", re.IGNORECASE),
    re.compile(r"UPDATE\s+(OR\s+\w+\s+)?faktura_(sprzedazy|zakupu)", re.IGNORECASE),
    re.compile(r"DELETE\s+FROM\s+faktura_(sprzedazy|zakupu)", re.IGNORECASE),
)


def test_regula_6_bank_nie_pisze_do_faktur():
    """Reguła 6: `bank/**` nie zawiera literału
    SQL piszącego do `faktura_sprzedazy` ani `faktura_zakupu`.

    `bank/rozrachunki.py` i `bank/README.md` twierdzą: moduł `bank`
    nigdy nie modyfikuje te dwie tabele — "faktura opłacona" jest u
    niego zawsze WYPROWADZONE przez JOIN z
    `wyciag_pozycja.faktura_sprzedazy_id` (ustawianym wyłącznie przez
    `bank.dopasowanie`), nigdy osobno zapisanym stanem. Zweryfikowane w
    audycie jako prawdziwe, ale nieegzekwowane — `bank` nie był
    wspomniany w tym pliku ani razu. Test, jak reguła 4, łapie tylko
    mechaniczny sygnał (literał SQL), nie odróżnia go od np. literału w
    komentarzu czy teście wewnątrz `bank/`; to świadomy kompromis, nie
    próba semantycznej analizy."""
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(BANK_ROOT):
        drzewo = _parsuj(sciezka)
        wzgledna = sciezka.relative_to(SRC_ROOT)
        for tekst in _stale_tekstowe(drzewo):
            for wzorzec in _LITERALY_ZAPISU_FAKTUR:
                if wzorzec.search(tekst):
                    naruszenia.append(f"{wzgledna}: literał SQL zawiera {wzorzec.pattern!r}")

    assert not naruszenia, f"bank/** pisze do faktura_sprzedazy/faktura_zakupu: {naruszenia}"


def _pakiety_domenowe() -> tuple[str, ...]:
    """Wszystkie pakiety `eliczydlo.<X>` OPRÓCZ `core` — wyliczone
    DYNAMICZNIE z drzewa katalogów (obecność `__init__.py`), nie zaszyte
    na sztywno jako lista nazw. Dodanie nowego pakietu domenowego
    (rzadkie, świadome zdarzenie architektoniczne, jak dodanie
    `dokumenty/`) automatycznie robi go zakazanym dla
    `core/` w regule niżej, bez zmiany tego pliku — to jest różnica
    między regułą pisaną na poziomie KIERUNKU a listą dzisiejszych
    pakietów, którą trzeba by ręcznie aktualizować."""
    return tuple(
        sorted(
            p.name
            for p in PACKAGE_ROOT.iterdir()
            if p.is_dir() and p.name != "core" and (p / "__init__.py").is_file()
        )
    )


def test_regula_7_core_nie_zalezy_od_zadnego_modulu_domenowego():
    """Reguła 7: `core/__init__.py` twierdzi
    „core nie zależy od niczego domenowego — jest fundamentem, na którym
    stoją wszystkie pozostałe moduły." To jest
    prawda (żaden plik `core/*.py` nie importuje niczego spoza
    `eliczydlo.core`), ale dotąd niczym nie egzekwowane — reguła 2 pilnuje
    JEDNEGO konkretnego kierunku tego samego kształtu (domena nie
    importuje `gui`); ten test pilnuje kierunku odwrotnego w drugą
    stronę: `core/**` nie importuje ŻADNEGO pakietu domenowego.

    Zbiór pakietów domenowych pochodzi z `_pakiety_domenowe` — wyliczony
    z drzewa katalogów, nie wpisany tu jako lista nazw do ręcznego
    utrzymania. Reguła zakazuje KIERUNKU (core -> domena), nie
    dzisiejszego zbioru importów `core/**` — legalny nowy import
    WEWNĄTRZ `eliczydlo.core` (albo z biblioteki standardowej / pakietu
    zewnętrznego) nie ma prawa jej poczerwienić."""
    zakazane = tuple(f"eliczydlo.{nazwa}" for nazwa in _pakiety_domenowe())
    assert zakazane, (
        "Brak wykrytych pakietów domenowych do wykluczenia — "
        "`_pakiety_domenowe()` jest ślepa i reguła nic by nie sprawdzała."
    )

    naruszenia = []
    for sciezka in _wszystkie_pliki_py(CORE_ROOT):
        for trafienie in _importuje_ktorykolwiek(_parsuj(sciezka), zakazane):
            naruszenia.append(f"{sciezka.relative_to(SRC_ROOT)}: import {trafienie}")

    assert not naruszenia, (
        "core/** importuje moduł domenowy — kierunek zależności odwrócony "
        f"(core/__init__.py deklaruje: fundament, zero zależności domenowych): {naruszenia}"
    )


# ---------------------------------------------------------------------
# Reguła 8: brama toru KPiR stoi w warstwie usług
#
# Jedyna sekcja tego pliku, która URUCHAMIA kod produkcyjny — powód w
# docstringu modułu. Dwie listy IMIENNE, nie pętla po `dir`: pierwsza
# bez drugiej kusiłaby do „zbramkujmy wszystko i będzie zielono", a to
# zabrałoby spółce ewidencję wpłat (VAT i zaliczki CIT), almanach
# przepisów i urząd skarbowy właściwy dla VAT.
# ---------------------------------------------------------------------

#: Rok obrotowy syntetycznej spółki reguły 8 — daty w wywołaniach niżej
#: mieszczą się w nim, żeby odmowa nie mogła paść z powodu okresu.
_R8_START = date(2027, 1, 1)
_R8_KONIEC = date(2027, 12, 31)
_R8_DZIS = date(2027, 3, 10)
_R8_OKRES = "2027-02"
_R8_ADRES = pit36_xml.AdresPolski(
    wojewodztwo="mazowieckie",
    powiat="Warszawa",
    gmina="Warszawa",
    miejscowosc="Warszawa",
    kod_pocztowy="00-001",
    nr_domu="1",
)

# Lista A z założeń: funkcje
#: `uslugi.podatki`, które liczą PIT albo składkę zdrowotną
#: PRZEDSIĘBIORCY, albo opisują OSOBĘ. Każda ma odmówić spółce.
_R8_ADRES_PIT36 = AdresPolski(
    wojewodztwo="mazowieckie", powiat="warszawski", gmina="Warszawa", miejscowosc="Warszawa",
    kod_pocztowy="00-001", nr_domu="1",
)
_R8_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    # Kwartalna zaliczka PIT osoby fizycznej: brama `wymagaj_kpir` przed odczytem terminu.
    "pit_kwartal_po_zakonczeniu": lambda cfg, conn: uslugi_podatki.pit_kwartal_po_zakonczeniu(cfg, conn, _R8_OKRES),
    # Okresy wspólnika właściciela JDG: odczyt, poprawka i usunięcie stoją pod `wymagaj_kpir`, jak zapis.
    "lista_okresow_wspolnika": lambda cfg, conn: uslugi_podatki.lista_okresow_wspolnika(cfg, conn),
    "popraw_okres_wspolnika": lambda cfg, conn: uslugi_podatki.popraw_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 wspólnik"),
        okres_id=1,
        obowiazuje_od_tekst=_R8_START.isoformat(),
        obowiazuje_do_tekst="",
    ),
    "usun_okres_wspolnika": lambda cfg, conn: uslugi_podatki.usun_okres_wspolnika(
        cfg, conn, kontekst=kontekst_testowy("reguła 8 wspólnik"), okres_id=1
    ),
    "dane_zaliczki": lambda cfg, conn: uslugi_podatki.dane_zaliczki(cfg, conn, _R8_OKRES),
    "symbol_zaliczki_pit": lambda cfg, conn: uslugi_podatki.symbol_zaliczki_pit(cfg, conn, _R8_OKRES),
    # Nazwa i symbol zaliczki PIT z formy profilu. Dla `sp_cywilna=False` symbol idzie przez `symbol_zaliczki_pit`,
    # czyli brama `wymagaj_kpir`, która odmawia spółce z o.o. i spółce cywilnej, zanim cokolwiek przeczyta.
    "nazwa_i_symbol_zaliczki_pit": lambda cfg, conn: uslugi_podatki.nazwa_i_symbol_zaliczki_pit(
        cfg, conn, _R8_OKRES, sp_cywilna=False
    ),
    # Zmienia zaliczkę PIT za miesiąc na ryczałcie na zaliczkę ryczałtu: rodzaj PIT przedsiębiorcy, więc brama JDG.
    "przeklasyfikuj_zaliczke_na_ryczalt": lambda cfg, conn: uslugi_podatki.przeklasyfikuj_zaliczke_na_ryczalt(
        cfg, conn, 1, kontekst=kontekst_testowy("reguła 8"), potwierdzono=True
    ),
    "tytul_doplaty_z_zeznania": lambda cfg, conn: uslugi_podatki.tytul_doplaty_z_zeznania(
        cfg, conn, 2026
    ),
    "dane_skladki_zdrowotnej": lambda cfg, conn: uslugi_podatki.dane_skladki_zdrowotnej(
        cfg, conn, _R8_OKRES, dzisiaj=_R8_DZIS
    ),
    "zapisz_wydruk_skladki": lambda cfg, conn: uslugi_podatki.zapisz_wydruk_skladki(
        cfg, conn, rok_skladkowy=2027, dzis=_R8_DZIS
    ),
    "pobierz_dane_pit36_roczny": lambda cfg, conn: uslugi_podatki.pobierz_dane_pit36_roczny(
        cfg, conn, 2027
    ),
    "zapisz_wydruk_pit36": lambda cfg, conn: uslugi_podatki.zapisz_wydruk_pit36(cfg, conn, 2027),
    # Napisy formularza (okno, strona, CLI) przechodzą przez tę samą bramę w `zapisz_dane_pit36`.
    "zapisz_dane_pit36_z_napisow": lambda cfg, conn: uslugi_podatki.zapisz_dane_pit36_z_napisow(
        cfg,
        conn,
        2027,
        kontekst=kontekst_testowy("zeznanie PIT-36 w teście"),
        wojewodztwo="mazowieckie",
        powiat="Warszawa",
        gmina="Warszawa",
        miejscowosc="Warszawa",
        kod_pocztowy="00-001",
        nr_domu="1",
    ),
    "opis_dane_pit36": lambda cfg, conn: uslugi_podatki.opis_dane_pit36(cfg, conn, 2027),
    "pola_danych_pit36": lambda cfg, conn: uslugi_podatki.pola_danych_pit36(cfg, conn, 2027),
    "pobierz_dane_danina_solidarnosciowa": (
        lambda cfg, conn: uslugi_podatki.pobierz_dane_danina_solidarnosciowa(cfg, conn, 2027)
    ),
    "zapisz_wydruk_danina_solidarnosciowa": (
        lambda cfg, conn: uslugi_podatki.zapisz_wydruk_danina_solidarnosciowa(cfg, conn, 2027)
    ),
    "dane_platnosci": lambda cfg, conn: uslugi_podatki.dane_platnosci(
        cfg, conn, _R8_OKRES, dzisiaj=_R8_DZIS
    ),
    "dane_profili_podatkowych": lambda cfg, conn: uslugi_podatki.dane_profili_podatkowych(
        cfg, conn, na_dzien=_R8_DZIS
    ),
    "zapisz_profil_podatkowy": lambda cfg, conn: uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        obowiazuje_od_tekst=_R8_START.isoformat(),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy",
        adres_urzedu="ul. Testowa 1, 80-000 Gdańsk",
    ),
    "zaplanuj_zmiane_profilu": lambda cfg, conn: uslugi_podatki.zaplanuj_zmiane_profilu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        obowiazuje_od_tekst=_R8_DZIS.isoformat(),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy",
        adres_urzedu="ul. Testowa 1, 80-000 Gdańsk",
    ),
    "popraw_profil": lambda cfg, conn: uslugi_podatki.popraw_profil(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        profil_id=1,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy",
        adres_urzedu="ul. Testowa 1, 80-000 Gdańsk",
    ),
    "ustaw_metode_kasowa": lambda cfg, conn: uslugi_podatki.ustaw_metode_kasowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        profil_id=1,
        metoda_kasowa=True,
    ),
    "pobierz_historie_profili": lambda cfg, conn: uslugi_podatki.pobierz_historie_profili(
        cfg, conn, 1
    ),
    "dane_profili_ubezpieczeniowych": (
        lambda cfg, conn: uslugi_podatki.dane_profili_ubezpieczeniowych(
            cfg, conn, na_dzien=_R8_DZIS
        )
    ),
    "zapisz_profil_ubezpieczonego": lambda cfg, conn: uslugi_podatki.zapisz_profil_ubezpieczonego(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        imie="Jan",
        nazwisko="Testowy",
        pesel="00000000000",
        rola="przedsiebiorca",
    ),
    "zapisz_okres_ubezpieczenia": lambda cfg, conn: uslugi_podatki.zapisz_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=1,
        kod_tytulu="05 11 00",
        obowiazuje_od_tekst=_R8_START.isoformat(),
        obowiazuje_do_tekst=None,
        zakres_skladek=("zdrowotna",),
        podstawa_zdrowotnej="liniowy",
    ),
    "zamknij_okres_ubezpieczenia": lambda cfg, conn: uslugi_podatki.zamknij_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        okres_id=1,
        obowiazuje_do_tekst="2026-12-31",
        potwierdzam_korekte_dra=False,
    ),
    "dezaktywuj_osobe_ubezpieczenia": lambda cfg, conn: uslugi_podatki.dezaktywuj_osobe_ubezpieczenia(
        cfg, conn, kontekst=kontekst_testowy("reguła 8"), ubezpieczony_id=1
    ),
    "przywroc_osobe_ubezpieczenia": lambda cfg, conn: uslugi_podatki.przywroc_osobe_ubezpieczenia(
        cfg, conn, kontekst=kontekst_testowy("reguła 8"), ubezpieczony_id=1
    ),
    "popraw_podstawe_okresu": lambda cfg, conn: uslugi_podatki.popraw_podstawe_okresu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        okres_id=1,
        podstawa_tekst="5652,00",
        potwierdzam_korekte_dra=False,
    ),
    "zapisz_podstawe_mzp": lambda cfg, conn: uslugi_podatki.zapisz_podstawe_mzp(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=1,
        rok=2027,
        kwota_tekst="2465,76",
        potwierdzam_korekte_dra=False,
    ),
    "zapisz_skladke_reczna": lambda cfg, conn: uslugi_podatki.zapisz_skladke_reczna(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        miesiac="2026-07",
        kwota_tekst="1234,56",
    ),
    "zapisz_ulge_skladkowa": lambda cfg, conn: uslugi_podatki.zapisz_ulge_skladkowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        okres_ubezpieczenia_id=1,
        rodzaj="ulga_na_start",
        obowiazuje_od_tekst=_R8_START.isoformat(),
        obowiazuje_do_tekst=None,
        podstawa_prawna="art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
        byly_pracodawca=False,
    ),
    "usun_okres_ubezpieczenia": lambda cfg, conn: uslugi_podatki.usun_okres_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        okres_id=1,
        potwierdzam_korekte_dra=False,
    ),
    "usun_ulge_skladkowa": lambda cfg, conn: uslugi_podatki.usun_ulge_skladkowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ulga_id=1,
        potwierdzam_korekte_dra=False,
    ),
    "pobierz_historie_ubezpieczenia": (
        lambda cfg, conn: uslugi_podatki.pobierz_historie_ubezpieczenia(cfg, conn, 1)
    ),
    "rozliczenie_roczne_skladki": lambda cfg, conn: uslugi_podatki.rozliczenie_roczne_skladki(
        cfg, conn, rok_skladkowy=2027, dzis=_R8_DZIS
    ),
    "dane_rozliczenia_rocznego": lambda cfg, conn: uslugi_podatki.dane_rozliczenia_rocznego(
        cfg, conn, 2027, dzis=_R8_DZIS
    ),
    # zeznanie PIT-36L osoby fizycznej.
    "zeznanie_pit36l_xml": lambda cfg, conn: uslugi_podatki.zeznanie_pit36l_xml(
        cfg, conn, 2026, dzis=_R8_DZIS
    ),
    # zeznanie PIT-36(32) osoby fizycznej i jego dane wpisywane przez człowieka
    # (adres, małżonek, ulgi z migracji 0218): bramka JDG przed każdym zapisem.
    "zeznanie_pit36_xml": lambda cfg, conn: uslugi_podatki.zeznanie_pit36_xml(cfg, conn, 2026, dzis=_R8_DZIS),
    "zapisz_dane_pit36": lambda cfg, conn: uslugi_podatki.zapisz_dane_pit36(
        cfg, conn, 2026, adres=_R8_ADRES_PIT36, malzonek=None
    ),
    "pokaz_ulgi_pit36": lambda cfg, conn: uslugi_podatki.pokaz_ulgi_pit36(cfg, conn, 2026),
    "dodaj_ulge_pit36": lambda cfg, conn: uslugi_podatki.dodaj_ulge_pit36(
        cfg, conn, 2026, "ikze", kontekst=kontekst_testowy("reguła 8"), data_wplaty="2026-03-01", kwota=Decimal("100.00")
    ),
    "usun_ulge_pit36": lambda cfg, conn: uslugi_podatki.usun_ulge_pit36(
        cfg, conn, 2026, "internet", kontekst=kontekst_testowy("reguła 8")
    ),
    # MZP to tytuł JDG (art. 8 ust. 6 pkt 1 u.s.u.s.); na spółce odmawia
    # od razu, bo profil podatkowy (forma opodatkowania roku poprzedniego)
    # nie istnieje.
    "wylicz_podstawe_mzp": lambda cfg, conn: uslugi_podatki.wylicz_podstawe_mzp(
        cfg, conn, rok=2027
    ),
    # Wspólnik jednoosobowej spółki z o.o. to osoba fizyczna z JDG: okres i składka zdrowotna wspólnika
    # idą przez bramę JDG (`wymagaj_kpir`) przed jakimkolwiek zapisem.
    "zapisz_okres_wspolnika": lambda cfg, conn: uslugi_podatki.zapisz_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        obowiazuje_od_tekst="2027-03-01",
        obowiazuje_do_tekst=None,
    ),
    "zamknij_okres_wspolnika": lambda cfg, conn: uslugi_podatki.zamknij_okres_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        obowiazuje_do_tekst="2027-06-30",
    ),
    "ustaw_tytul_skladek_wspolnika": lambda cfg, conn: uslugi_podatki.ustaw_tytul_skladek_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        tytul_skladek_tekst="wspolnik",
    ),
    "ustaw_chorobowa_wspolnika": lambda cfg, conn: uslugi_podatki.ustaw_chorobowa_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        chorobowa_tekst="tak",
    ),
    "skladka_zdrowotna_wspolnika": lambda cfg, conn: uslugi_podatki.skladka_zdrowotna_wspolnika(
        cfg, conn, miesiac="2027-03"
    ),
    # Tytuł przelewu zaliczki PIT czyta symbol z `symbol_zaliczki_pit`, a ten odmawia spółce przez bramę JDG.
    "tytul_zaliczki_pit": lambda cfg, conn: uslugi_podatki.tytul_zaliczki_pit(cfg, conn, _R8_OKRES, "1122003017"),
}

#: Funkcje z listy A, które spółce cywilnej NIE odmawiają kodem PIT. `dane_platnosci` zostawia jej VAT
#: (commit 29052afc3, skutek w `test_spolka_cywilna_platnosci.py`): spółka cywilna przechodzi tam bramę
#: księgi, a nie bramę PIT, więc odmowa kodem PIT byłaby błędem.
_R8_CYWILNA_PRZEPUSZCZA = frozenset({"dane_platnosci"})


def _osoba_r8(conn: sqlite3.Connection) -> int:
    """Osoba w kartotece spółki, bo kartoteka podstaw odmawia zapisu dla nieistniejącego id."""
    return podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Ewa", nazwisko="Testowa", pesel="87010112349", rola="pracownik"
    )


def _okno_etatu_r8(cfg: Konfiguracja, conn: sqlite3.Connection) -> int:
    """Zakłada okno podstawy z etatu osobie spółki i zwraca jego id, bo poprawka i usunięcie biorą okno po id."""
    uid = _osoba_r8(conn)
    uslugi_podatki.zapisz_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=uid,
        miesiac_od="2026-07",
        miesiac_do=None,
        kwota_tekst="4806,00",
    )
    return int(conn.execute("SELECT id FROM podstawa_etatu WHERE ubezpieczony_id = ?", (uid,)).fetchone()[0])


def _popraw_etat_r8(cfg: Konfiguracja, conn: sqlite3.Connection) -> str:
    """Poprawka kwoty okna bez rozliczonych miesięcy: nowe miesiące są te same, więc usługa idzie bez korekty DRA."""
    return uslugi_podatki.popraw_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        okno_id=_okno_etatu_r8(cfg, conn),
        miesiac_od="2026-07",
        miesiac_do=None,
        kwota_tekst="5000,00",
        potwierdzam_korekte_dra=False,
    )


def _usun_etat_r8(cfg: Konfiguracja, conn: sqlite3.Connection) -> str:
    """Usunięcie okna bez rozliczonych miesięcy: nie zmienia składek, więc przechodzi bez korekty DRA."""
    return uslugi_podatki.usun_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        okno_id=_okno_etatu_r8(cfg, conn),
        potwierdzam_korekte_dra=False,
    )


def _zamknij_etat_r8(cfg: Konfiguracja, conn: sqlite3.Connection) -> str:
    """Usługa zamyka tylko otwarte okno podstawy z etatu, więc najpierw takie okno zakłada osobie spółki."""
    uid = _osoba_r8(conn)
    uslugi_podatki.zapisz_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=uid,
        miesiac_od="2026-07",
        miesiac_do=None,
        kwota_tekst="4806,00",
    )
    return uslugi_podatki.zamknij_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=uid,
        miesiac_do="2026-12",
        potwierdzam_korekte_dra=False,
    )


def _wynik_miesiaca_zerowy() -> WynikMiesiaca:
    """Wynik miesiąca z zerami tam, gdzie pole jest kwotą, i napisami tam, gdzie pole jest tekstem.
    Funkcja jawnie wspólna czyta tylko kwoty narastająco, więc zera wystarczą."""
    napisy = {
        "miesiac": _R8_OKRES,
        "miesiac_podstawy_skladki": _R8_OKRES,
        "kod_tytulu_skladek": "051000",
    }
    return WynikMiesiaca(
        **{
            pole.name: napisy.get(pole.name, Decimal("0"))
            for pole in dataclasses.fields(WynikMiesiaca)
            if pole.default is dataclasses.MISSING
        }
    )


#: Lista B z założeń: funkcje `uslugi.podatki` JAWNIE WSPÓLNE dla obu form.
#: Bramy nie dostają i dostać nie mogą — ewidencja wpłat jest jedna dla
#: obu form (od migracji 0037 przyjmuje `zaliczka_cit`), almanach
#: przepisów opisuje ustawę, a nie podmiot, a `odbiorca_urzedu_
#: skarbowego` dotyczy PIT-36L **i VAT** i woła ją krok 6 obu form
#: (`uslugi.rozliczenie`).
_R8_JAWNIE_WSPOLNE: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    # Kwota zaliczki za kwartał z gotowego wyniku miesiąca (narastająco minus należne wcześniej): arytmetyka, bez bazy.
    "zaliczka_kwartalu_po_zakonczeniu": lambda cfg, conn: uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(
        _wynik_miesiaca_zerowy()
    ),
    # Tekst wyniku składki wspólnika z gotowego wyniku domenowego; nie czyta bazy ani formy prawnej.
    "opis_skladki_zdrowotnej_wspolnika": lambda cfg, conn: uslugi_podatki.opis_skladki_zdrowotnej_wspolnika(
        podatki_wspolnik.SkladkaWspolnika(
            miesiac="2027-03", podstawa=Decimal("9000.00"), skladka=Decimal("810.00")
        )
    ),
    # Zamienia tekst z okna, strony albo CLI na odpowiedź; nie liczy nic o formie prawnej.
    # Wynik zapisu zeznania PIT-36 zamienia na tekst; nie liczy nic, a sam wynik może
    # powstać tylko pod bramą (`zeznanie_pit36_xml`).
    "wydruk_zeznania_pit36": lambda cfg, conn: uslugi_podatki.wydruk_zeznania_pit36(
        uslugi_podatki.ZeznaniePit36Xml(
            rok=2027,
            sciezka=Path("2027-pit36.xml"),
            sposob_rozliczenia=1,
            podatek_nalezny=Decimal("0"),
            podatek_do_zaplaty=Decimal("0"),
            nadplata=Decimal("0"),
            dodatkowy_zwrot=Decimal("0"),
            zalacznik_pit_o=False,
            sha256="0" * 64,
        )
    ),
    "wylaczenia_art113_z_tekstu": lambda cfg, conn: uslugi_podatki.wylaczenia_art113_z_tekstu("brak"),
    # Kartoteka podstaw z etatu jest o osobie: zleceniobiorca spółki w zbiegu ma tę samą podstawę,
    # co zleceniobiorca JDG, a pozycja listy płac czyta ją stąd.
    "zapisz_podstawe_etatu": lambda cfg, conn: uslugi_podatki.zapisz_podstawe_etatu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=_osoba_r8(conn),
        miesiac_od="2026-07",
        miesiac_do=None,
        kwota_tekst="4806,00",
    ),
    # Zamknięcie otwartego okna: ostatni miesiąc podaje właściciel, program nie zgaduje końca.
    "zamknij_podstawe_etatu": _zamknij_etat_r8,
    # Poprawka danych osoby zmienia tylko imię i nazwisko: PESEL i okresy zostają, więc bez bramy i bez korekty DRA.
    "popraw_osobe_ubezpieczenia": lambda cfg, conn: uslugi_podatki.popraw_osobe_ubezpieczenia(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        ubezpieczony_id=_osoba_r8(conn),
        imie="Ewa",
        nazwisko="Nowak",
    ),
    # Poprawka i usunięcie okna podstawy z etatu: tak jak zapis okna, bez bramy KPiR (CLI jest poza bramą).
    "popraw_podstawe_etatu": _popraw_etat_r8,
    "usun_podstawe_etatu": _usun_etat_r8,
    "lista_podstaw_etatu": lambda cfg, conn: uslugi_podatki.lista_podstaw_etatu(
        cfg, conn, ubezpieczony_id=_osoba_r8(conn)
    ),
    "dane_ewidencji_wplat": lambda cfg, conn: uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2027),
    # Ryczałt 12 % z zleceń (art. 30 ust. 1 pkt 5a) płaci płatnik obu form, a funkcja czyta tylko
    # zatwierdzone listy płac; kwota idzie do płatności, zaległości i skrzynki PIT-8AR tą samą drogą.
    "podatek_ryczaltu_zlecen_po_miesiacu": lambda cfg, conn: uslugi_podatki.podatek_ryczaltu_zlecen_po_miesiacu(
        conn
    ),
    # Tekst o nadpłacie PIT-4 przy zaległości PIT-8AR: czyta ewidencję i listy, niczego nie zapisuje.
    "uwaga_nadplaty_pit4_przy_pit8ar": lambda cfg, conn: uslugi_podatki.uwaga_nadplaty_pit4_przy_pit8ar(
        conn, "2027-03"
    ),
    "zapisz_wplate": lambda cfg, conn: uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        rodzaj="zaliczka_cit",
        data_tekst="2027-03-20",
        okres=_R8_OKRES,
        kwota_tekst="1000,00",
        uwagi=None,
    ),
    # Zapis z tytułem przelewu: ta sama wpłata co `zapisz_wplate`, tytuł tylko czytany po zapisie.
    "zapisz_wplate_i_tytul": lambda cfg, conn: uslugi_podatki.zapisz_wplate_i_tytul(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        rodzaj="zaliczka_cit",
        data_tekst="2027-03-20",
        okres=_R8_OKRES,
        kwota_tekst="1000,00",
    ),
    # Wiersz wpłaty dla obu form (składki płatnika, zaliczki): bez bramy, jak `zapisz_wplate`.
    "zapisz_wiersz_wplaty": lambda cfg, conn: _r8_zapisz_wiersz_wplaty(conn),
    # Ostrzeżenie o powtórzonej wpłacie czyta tylko ewidencję wpłat (rodzaj, okres, kwota) i niczego nie odmawia.
    # Nie przyjmuje konfiguracji ani formy, więc przepuszcza obie formy: spółkę (składki płatnika z dekretem)
    # i JDG (składki płatnika w kol. 15). Wołają je zapis wpłaty i zatwierdzenie składek płatnika.
    "ostrzezenie_powtorki_wplaty": lambda cfg, conn: uslugi_podatki.ostrzezenie_powtorki_wplaty(
        conn, id_wplaty=0, rodzaj="zaliczka_cit", okres=_R8_OKRES, kwota=Decimal("1000.00")
    ),
    "ustal_okres_wplaty_cit": lambda cfg, conn: _r8_ustal_okres_wplaty(cfg, conn),
    "usun_wplate": lambda cfg, conn: uslugi_podatki.usun_wplate(
        cfg,
        conn,
        uslugi_podatki.zapisz_wplate(
            cfg,
            conn,
            kontekst=kontekst_testowy("reguła 8"),
            rodzaj="vat",
            data_tekst="2027-03-25",
            okres=_R8_OKRES,
            kwota_tekst="500,00",
            uwagi=None,
        ),
        kontekst=kontekst_testowy("reguła 8"),
    ),
    "zrodla_reguly": lambda cfg, conn: uslugi_podatki.zrodla_reguly(
        cfg, conn, rejestr_regul.CIT_STAWKA_PODSTAWOWA, _R8_DZIS
    ),
    "odbiorca_urzedu_skarbowego": lambda cfg, conn: uslugi_podatki.odbiorca_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(2027, 2, 1),
        ostatni_dzien_okresu=date(2027, 2, 28),
        data_wytworzenia=_R8_DZIS,
    ),
    "rozstrzygnij_odbiorce_urzedu_skarbowego": lambda cfg, conn: uslugi_podatki.rozstrzygnij_odbiorce_urzedu_skarbowego(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(2027, 2, 1),
        ostatni_dzien_okresu=date(2027, 2, 28),
        data_wytworzenia=_R8_DZIS,
    ),
    # Próg z rejestru reguł (art. 81 § 2b OP) jest jeden dla obu form; nie czyta formy prawnej.
    "prog_uzasadnienia_korekty": lambda cfg, conn: uslugi_podatki.prog_uzasadnienia_korekty(
        cfg, conn, na_dzien=date(2027, 2, 1)
    ),
    # Ewidencja wpłat jest jedna dla obu form: lista zaliczek CIT czekających na okres czyta ją bez formy prawnej.
    "zaliczki_cit_bez_okresu": lambda cfg, conn: uslugi_podatki.zaliczki_cit_bez_okresu(conn),
}


@pytest.fixture
def spolka_r8(tmp_path: Path):
    """Syntetyczna spółka założona PROCEDURĄ STARTU, nie ręcznym
    `Konfiguracja`: gałąź `sp_zoo` szablonu `config.toml` nie ma
    sekcji `[podatnik]`, więc konfiguracja zbudowana ręcznie
    przepuściłaby kod, który na prawdziwym configu spółki i tak by się
    wywrócił."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("reguła 8: założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Reguła 8 sp. z o.o.",
        data_rozpoczecia=_R8_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_cywilna_r8(tmp_path: Path):
    """Spółka cywilna założona procedurą startu. Nie płaci PIT (art. 8 ust. 1 ustawy o PIT), ale
    prowadzi KPiR, więc przechodzi `wymagaj_ksiege_podatkowej`. Tylko ona odróżnia obie bramy:
    spółka z o.o. dostaje odmowę od każdej z nich."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka_cywilna",
        kontekst=kontekst_testowy("reguła 8: założenie spółki cywilnej"),
        nip=NIP_TESTOWY,
        nazwa="Reguła 8 sp. cywilna",
        data_rozpoczecia=_R8_START,
        forma_prawna="sp_cywilna",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def _stan_bazy(conn: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """Liczba wierszy I SUMA KONTROLNA TREŚCI każdej tabeli użytkownika
    — dowód „brak zapisu” liczony SELECT-em, a nie zaufaniem do
    komunikatu odmowy.

    Sama liczba wierszy tego nie dowodzi: odmowa, która NADPISUJE
    istniejący wiersz albo zamienia jeden na drugi, zostawia licznik
    nietknięty i przechodzi. Odcisk treści zamyka tę dziurę — i robi to
    dla WSZYSTKICH tabel naraz, bo test nie ma prawa z góry wiedzieć,
    którą tabelę tknie funkcja, która właśnie przestała odmawiać.

    Wiersze są sortowane po swoim `repr`, a nie po kluczu: kolejność
    zwracana przez `SELECT *` bez `ORDER BY` nie jest gwarantowana, a
    porównywanie typów wprost wywróciłoby się na kolumnach z `NULL`.
    Odcisk ma być stabilny dla tej samej TREŚCI, nie dla kolejności."""
    tabele = [
        w[0]
        for w in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]
    stan: dict[str, tuple[int, str]] = {}
    for tabela in tabele:
        wiersze = conn.execute(f"SELECT * FROM {tabela}").fetchall()  # noqa: S608
        odcisk = hashlib.sha256(
            "\n".join(sorted(repr(tuple(w)) for w in wiersze)).encode("utf-8")
        ).hexdigest()
        stan[tabela] = (len(wiersze), odcisk)
    return stan


def _r8_zapisz_wiersz_wplaty(conn: sqlite3.Connection) -> int:
    """Wiersz wpłaty bez `uslugi.podatki.zapisz_wplate`. Funkcja zapisu wiersza sama nie
    otwiera operacji (kontekst dziennika), więc wołający otwiera ją tak jak ta usługa."""
    kontekst = kontekst_testowy("reguła 8")
    with operacja(conn, kontekst), transakcja(conn):
        return uslugi_podatki.zapisz_wiersz_wplaty(
            conn,
            kontekst=kontekst,
            rodzaj="zaliczka_cit",
            data_wplaty=date(2027, 3, 20),
            okres=_R8_OKRES,
            kwota=Decimal("1000.00"),
            uwagi=None,
            dokument_id=None,
            ponownie_uzyty=False,
        )


def _r8_ustal_okres_wplaty(cfg: Konfiguracja, conn: sqlite3.Connection) -> None:
    """Uzupełnienie okresu zaliczki CIT przechodzi spółkę. Spółka reguły 8 ma jeden okres, więc
    miesiąc nie dzieli granicy i program odmawia, bo nie ma czego uzupełniać. To odmowa z
    przyczyny danych, nie formy prawnej, więc test patrzy tylko na `KonfiguracjaError`."""
    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        rodzaj="zaliczka_cit",
        data_tekst="2027-03-20",
        okres=_R8_OKRES,
        kwota_tekst="1000,00",
        uwagi=None,
    )
    try:
        uslugi_podatki.ustal_okres_wplaty_cit(
            cfg,
            conn,
            kontekst=kontekst_testowy("reguła 8"),
            id_wplaty=id_wplaty,
            okres_obrotowy_id=1,
        )
    except NieprawidloweDaneError:
        pass


@pytest.mark.parametrize("nazwa", sorted(_R8_POD_BRAMA))
def test_regula_8_funkcje_pod_brama_odmawiaja_spolce(nazwa, spolka_r8):
    """Reguła 8, lista A: każda z 52 funkcji `uslugi.podatki` liczących
    PIT albo składkę zdrowotną przedsiębiorcy ODMAWIA spółce — i robi to
    W USŁUDZE, bo test woła funkcję wprost, z pominięciem dyspozytora
    `__main__` (przyczyna źródłowa: do `wymagaj_kpir`
    wołało WYŁĄCZNIE `__main__._brama_kpir`, więc okno przechodziło obok
    odmowy i pokazywało spółce policzoną składkę przedsiębiorcy).

    Parametryzacja po NAZWIE, a nie jedna pętla w jednym teście: przy
    usunięciu jednej bramy raport ma powiedzieć, KTÓREJ funkcji brakuje,
    a nie „lista nie przeszła"."""
    cfg, conn = spolka_r8
    przed = _stan_bazy(conn)

    with pytest.raises(KonfiguracjaError) as blad:
        _R8_POD_BRAMA[nazwa](cfg, conn)

    # Sama klasa nie dowodzi bramy: część tych funkcji rzuca KonfiguracjaError także bez bramy,
    # gdy spółka nie ma sekcji [podatnik]. Kod odmowy `wymagaj_kpir` dla spółki z o.o. to
    # forma_prawna_bez_kpir; spółka cywilna ma swój kod (test niżej).
    assert blad.value.kod == "konfiguracja.forma_prawna_bez_kpir"

    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła, ale ZMIENIŁA stan bazy — nowy wiersz albo "
        "zmieniona treść istniejącego. Brama musi paść PRZED jakimkolwiek "
        "zapisem, inaczej odmowa jest tylko komunikatem."
    )


@pytest.mark.parametrize("nazwa", sorted(set(_R8_POD_BRAMA) - _R8_CYWILNA_PRZEPUSZCZA))
def test_regula_8_funkcje_pit_odmawiaja_spolce_cywilnej(nazwa, spolka_cywilna_r8):
    """Reguła 8, lista A na spółce cywilnej. `wymagaj_kpir` odmawia jej z kodem
    `forma_prawna_bez_pit_spolki` (art. 8 ust. 1 ustawy o PIT), a funkcja pod bramą
    `wymagaj_ksiege_podatkowej` by ją przepuściła. Spółka z o.o. z listy wyżej nie
    wykryje zamiany bramy, bo odmawia jej obu."""
    cfg, conn = spolka_cywilna_r8
    przed = _stan_bazy(conn)

    with pytest.raises(KonfiguracjaError) as blad:
        _R8_POD_BRAMA[nazwa](cfg, conn)

    assert blad.value.kod == "konfiguracja.forma_prawna_bez_pit_spolki"
    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła spółce cywilnej, ale ZMIENIŁA stan bazy."
    )


@pytest.mark.parametrize("nazwa", sorted(_R8_JAWNIE_WSPOLNE))
def test_regula_8_funkcje_jawnie_wspolne_przepuszczaja_spolke(nazwa, spolka_r8):
    """Reguła 8, lista B: 20 funkcji `uslugi.podatki` NIE MA prawa
    odmówić spółce. Bez tej listy poprzedni test kusiłby do
    „zbramkujmy wszystko i będzie zielono" — a wtedy spółka straciłaby
    jedyne miejsce, w którym zapisuje wpłatę VAT i zaliczki CIT.

    Pierwotnie ten test kończył się `except Exception: pass` — z
    uzasadnieniem, że „inne wyjątki (brak reguły na dzień, brak
    profilu) są dozwolone”. ZMIERZONE na świeżej spółce reguły 8:
    wszystkie pięć wywołań przechodzi BEZ ŻADNEGO wyjątku. Ta gałąź
    nigdy się nie wykonywała, a łykała wszystko — łącznie z
    `AttributeError` z literówki w samej liście i z awarią bazy.
    Dlatego jej nie ma: każdy inny wyjątek leci wyżej i czerwieni test.
    Gdy któraś z tych pięciu funkcji zacznie kiedyś legalnie odmawiać z
    innego powodu, jest to DECYZJA do zapisania (osobna gałąź z nazwaną
    klasą wyjątku), a nie powód do przywrócenia `except Exception`."""
    cfg, conn = spolka_r8
    try:
        _R8_JAWNIE_WSPOLNE[nazwa](cfg, conn)
    except KonfiguracjaError as odmowa:
        pytest.fail(
            f"`{nazwa}` jest jawnie wspólna dla obu form prawnych, a odmówiła "
            f"spółce: {odmowa}"
        )


def test_regula_8_wplata_zaliczki_cit_zostawia_wiersz(spolka_r8):
    """Dowód z bazy do listy B: wpłata zaliczki CIT spółki naprawdę
    powstaje. Sam brak `KonfiguracjaError` byłby deklaracją —
    dowodem jest wiersz w `wplata` i wpis w `dziennik_zdarzen`."""
    cfg, conn = spolka_r8

    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8"),
        rodzaj="zaliczka_cit",
        data_tekst="2027-03-20",
        okres=_R8_OKRES,
        kwota_tekst="1000,00",
        uwagi=None,
    )

    assert conn.execute(
        "SELECT COUNT(*) FROM wplata WHERE id = ? AND rodzaj = 'zaliczka_cit'",
        (id_wplaty,),
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wplata_zapisana' "
        "AND encja = 'wplata' AND encja_id = ?",
        (id_wplaty,),
    ).fetchone()[0] == 1


def test_regula_8_obie_listy_wyczerpuja_publiczne_funkcje_modulu():
    """Asercja ZUPEŁNOŚCI: nowa funkcja publiczna `uslugi.podatki` musi
    trafić do jednej z dwóch list — albo pod bramę, albo do jawnie
    wspólnych, z powodem. Bez tej asercji nowa funkcja licząca PIT
    wpadłaby do programu bez bramy i bez śladu, że ktokolwiek zadał
    pytanie o formę prawną."""
    publiczne = {
        nazwa
        for nazwa, obiekt in inspect.getmembers(uslugi_podatki, inspect.isfunction)
        if not nazwa.startswith("_") and obiekt.__module__ == uslugi_podatki.__name__
    }
    opisane = set(_R8_POD_BRAMA) | set(_R8_JAWNIE_WSPOLNE)

    assert publiczne == opisane, (
        "Rozjazd list reguły 8 z modułem `uslugi.podatki`:\n"
        f"  bez przypisania (dopisz do jednej z list, z powodem): {sorted(publiczne - opisane)}\n"
        f"  na liście, a nie ma ich w module (wykreśl): {sorted(opisane - publiczne)}"
    )
    assert len(_R8_POD_BRAMA) == 53 and len(_R8_JAWNIE_WSPOLNE) == 24, (
        "Zestawienie wylicza 53 funkcje pod bramą i 24 jawnie wspólne; "
        "usunięcie okresu ubezpieczenia `usun_okres_ubezpieczenia` jest pod bramą, bo jego CLI jest w bramie KPiR; "
        "poprawka osoby `popraw_osobe_ubezpieczenia` oraz poprawka i usunięcie podstawy z etatu "
        "(`popraw_podstawe_etatu`, `usun_podstawe_etatu`) są wspólne jak zapis podstawy, bo ich CLI jest poza bramą; "
        "nazwa i symbol zaliczki PIT z formy profilu (`nazwa_i_symbol_zaliczki_pit`) jest pod bramą, "
        "bo symbol zaliczki bierze z `symbol_zaliczki_pit`, a ta odmawia spółce; "
        "dochodzą pod bramę: `pit_kwartal_po_zakonczeniu` (kwartalna zaliczka PIT osoby fizycznej) "
        "oraz `lista_okresow_wspolnika`, `popraw_okres_wspolnika`, `usun_okres_wspolnika` (okresy wspólnika JDG); "
        "jawnie wspólna `zaliczka_kwartalu_po_zakonczeniu` (arytmetyka na gotowym wyniku miesiąca); "
        "zamknięcie okna podstawy z etatu `zamknij_podstawe_etatu` jest wspólne jak jej zapis; "
        "podstawa z etatu `zapisz_podstawe_etatu` i `lista_podstaw_etatu` są wspólne, "
        "bo kartoteka jest o osobie, a zleceniobiorca spółki w zbiegu ją też potrzebuje; "
        "napisowy zapis danych zeznania PIT-36 (`zapisz_dane_pit36_z_napisow`) i jego odczyt "
        "(`opis_dane_pit36`, `pola_danych_pit36`) są pod bramą, bo opisują osobę fizyczną; "
        "wydruk zapisanego zeznania (`wydruk_zeznania_pit36`) jest wspólny, bo tylko zamienia wynik na tekst; "
        "zeznanie PIT-36 w XML (`zeznanie_pit36_xml`) i zapis jego danych "
        "(`zapisz_dane_pit36`) są pod bramą, bo opisują osobę fizyczną; "
        "ulgi PIT-36 (`pokaz_ulgi_pit36`, `dodaj_ulge_pit36`, `usun_ulge_pit36`) są pod bramą, "
        "bo opisują dzieci, IKZE i darowizny osoby fizycznej; "
        "tytuł dopłaty z zeznania `tytul_doplaty_z_zeznania` jest pod bramą, "
        "bo symbol formularza (PIT-36L, PIT-36, PIT-28) to zeznanie osoby fizycznej; "
        "wybór tytułu składek wspólnika (`ustaw_tytul_skladek_wspolnika`) jest pod bramą, bo zapisuje "
        "decyzję o składkach właściciela JDG, którego zbieg z wspólnictwem dotyczy; "
        "odpowiedź o dobrowolną chorobową tego właściciela (`ustaw_chorobowa_wspolnika`) jest pod bramą z tego samego "
        "powodu; "
        "zamiana tekstu odpowiedzi o wyłączenia na krotkę (`wylaczenia_art113_z_tekstu`) "
        "nie liczy formy prawnej; "
        "ręczna suma składek za pierwszy niepełny miesiąc "
        "`zapisz_skladke_reczna` jest pod bramą, bo zapisuje składkę "
        "przedsiębiorcy, a spółka jej nie ma; "
        "zeznanie PIT-36L w XML dokłada `zeznanie_pit36l_xml` pod bramę, "
        "wyliczenie podstawy Małego ZUS Plus dokłada `wylicz_podstawe_mzp` "
        "pod bramę, a warstwa maszynowa rozstrzygnięcia odbiorcy dokłada "
        "`rozstrzygnij_odbiorce_urzedu_skarbowego` do wspólnych (opakowanie "
        "ekranowe jest już na liście, QR woła tę samą precedencję dla obu "
        "form prawnych); próg `prog_uzasadnienia_korekty` z rejestru reguł "
        "jest jeden dla obu form — zmiana tych liczb jest decyzją wymagająca "
        "uzasadnienia, nie poprawką w teście."
    )


# ---------------------------------------------------------------------
# Reguła 8, ciąg dalszy: listy imienne dla `uslugi.kpir`
# i `uslugi.faktury`
#
# asercja ZUPEŁNOŚCI reguły 8 istniała wyłącznie dla
# `uslugi.podatki`. 19 funkcji `uslugi/kpir.py` i 6 z
# `uslugi/faktury.py` też mają bramę `wymagaj_kpir`, ale żadna lista ich
# nie wyliczała — nowa funkcja w tych modułach mogła więc wejść do
# programu bez bramy i bez śladu, że ktokolwiek zadał pytanie o formę
# prawną. Poniżej ten sam wzorzec, z JEDNĄ różnicą, którą trzeba nazwać:
#
# Lista B `uslugi.podatki` jest BEHAWIORALNA (funkcje są wołane i mają
# nie odmówić). Dla `uslugi.kpir` i `uslugi.faktury` lista funkcji BEZ
# bramy jest sprawdzana ŹRÓDŁOWO — asercją, że w ciele nie ma wywołania
# bramy. Powód jest praktyczny i wypisany, żeby nikt nie brał tego za
# niedbalstwo: te funkcje to odczyty i eksporty wymagające kompletu
# danych KPiR (środek trwały w kartotece, remanent otwarcia, plik
# eksportu), więc wywołanie ich na PUSTEJ spółce mierzyłoby braki w
# danych, a nie obecność bramy. Pytanie „czy ta funkcja ma bramę” jest
# tu pytaniem o KOD, i na nie odpowiada kod.
# ---------------------------------------------------------------------

#: Funkcje `uslugi.kpir` pod bramą `wymagaj_kpir` — każda ma ODMÓWIĆ
#: spółce i nie zostawić po sobie ani jednego wiersza. Argumenty są
#: celowo minimalne (nieistniejące `id`, puste kwoty): brama pada jako
#: PIERWSZA instrukcja, więc do walidacji reszty argumentów i tak nie
#: dochodzi — a gdyby przestała, test wywali się na tym, że zamiast
#: odmowy przyszedł inny wyjątek.
_R8_KPIR_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    "zapisz_remanent_miesieczny": lambda cfg, conn: uslugi_kpir.zapisz_remanent_miesieczny(
        cfg, conn, kontekst=kontekst_testowy("reguła 8 KPiR"), miesiac=_R8_OKRES, wartosc=Decimal("0.00")
    ),
    "wycofaj_remanent_miesieczny": lambda cfg, conn: uslugi_kpir.wycofaj_remanent_miesieczny(
        cfg, conn, kontekst=kontekst_testowy("reguła 8 KPiR"), miesiac=_R8_OKRES
    ),
    "zapisane_remanenty_miesieczne": lambda cfg, conn: uslugi_kpir.zapisane_remanenty_miesieczne(cfg, conn, 2027),
    "zaksieguj_odpis_i_eksportuj": lambda cfg, conn: uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, 1, _R8_OKRES, kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
    "stornuj_odpis_i_eksportuj": lambda cfg, conn: uslugi_kpir.stornuj_odpis_i_eksportuj(
        cfg, conn, 1, _R8_OKRES, kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
    "zaksieguj_przychod_i_eksportuj": lambda cfg, conn: uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 KPiR"),
        rok=2027,
        miesiac=_R8_OKRES,
        data_zdarzenia=_R8_DZIS,
        nip_kontrahenta=NIP_TESTOWY,
        nazwa_kontrahenta="Kontrahent",
        opis="Usługa",
        kwota_netto=Decimal("100.00"),
        nip_pracodawcow=[],
    ),
    "zaksieguj_zakup_i_eksportuj": lambda cfg, conn: uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, 1, kontekst=kontekst_testowy("reguła 8 KPiR"), miesiac=_R8_OKRES, kolumna_kosztu="15"
    ),
    "zaksieguj_zakup": lambda cfg, conn: uslugi_kpir.zaksieguj_zakup(
        cfg, conn, 1, kontekst=kontekst_testowy("reguła 8 KPiR"), miesiac=_R8_OKRES, kolumna_kosztu="15"
    ),
    "zaksieguj_korekte_vat_po_utracie_i_eksportuj": lambda cfg, conn: uslugi_kpir.zaksieguj_korekte_vat_po_utracie_i_eksportuj(
        cfg, conn, kontekst=kontekst_testowy("reguła 8 KPiR"), rok=2026
    ),
    "oznacz_zakup_jako_reprezentacje": lambda cfg, conn: uslugi_kpir.oznacz_zakup_jako_reprezentacje(
        cfg, conn, kontekst=kontekst_testowy("reguła 8 KPiR"), faktura_zakupu_id=1, reprezentacja=True
    ),
    "ustaw_wynagrodzenie_natura": lambda cfg, conn: uslugi_kpir.ustaw_wynagrodzenie_natura(
        cfg, conn, wpis_id=1, kwota="1,00", kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
    "zamknij_miesiac_i_eksportuj": lambda cfg, conn: uslugi_kpir.zamknij_miesiac_i_eksportuj(
        cfg, conn, _R8_OKRES, kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
    "zamknij_rok_i_eksportuj": lambda cfg, conn: uslugi_kpir.zamknij_rok_i_eksportuj(
        cfg, conn, 2027, kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
    "zapisz_remanent_i_eksportuj": lambda cfg, conn: uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 KPiR"),
        rok=2027,
        data_spisu=_R8_START,
        wartosc=Decimal("0.00"),
    ),
    "zapisz_remanent_koncowy_i_eksportuj": (
        lambda cfg, conn: uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst_testowy("reguła 8 KPiR"),
            rok=2027,
            data_spisu=_R8_KONIEC,
            wartosc=Decimal("0.00"),
        )
    ),
    "zbadz_skladnik_i_eksportuj": lambda cfg, conn: uslugi_kpir.zbadz_skladnik_i_eksportuj(
        cfg,
        conn,
        1,
        kontekst=kontekst_testowy("reguła 8 KPiR"),
        data_zbycia=_R8_DZIS,
        przyczyna="sprzedaz",
        dokument="FV 1/2027",
    ),
    "drukuj_ksiege": lambda cfg, conn: uslugi_kpir.drukuj_ksiege(cfg, conn, 2027),
    "dodaj_regule_zakupu": lambda cfg, conn: uslugi_kpir.dodaj_regule_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 KPiR"),
        sprzedawca_nip=NIP_TESTOWY,
        kolumna_kosztu="15",
        prawo_do_odliczenia="pelne",
    ),
    "odrzuc_propozycje_reguly": lambda cfg, conn: uslugi_kpir.odrzuc_propozycje_reguly(
        cfg, conn, NIP_TESTOWY, kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
    "usun_regule_zakupu": lambda cfg, conn: uslugi_kpir.usun_regule_zakupu(
        cfg, conn, 0, kontekst=kontekst_testowy("reguła 8 KPiR")
    ),
}

#: Funkcje `uslugi.kpir` BEZ bramy, z powodem. Powód jest częścią listy,
#: a nie komentarzem obok: bez niego „nie ma bramy” nie da się odróżnić
#: od „zapomniano bramy”.
_R8_KPIR_BEZ_BRAMY: dict[str, str] = {
    "wymagaj_kpir": "to JEST brama, nie funkcja pod nią",
    "wymagaj_ksiege_podatkowej": "to JEST brama KPiR, nie funkcja pod nią",
    "placi_pit_osoby_fizycznej": "predykat formy prawnej dla nawigacji: nic nie czyta z bazy ani nie zapisuje",
    "wykaz_zakonczenia_dotyczy": "predykat formy prawnej dla wykazu z art. 24 ust. 3a: nic nie czyta z bazy ani nie zapisuje",
    "wykaz_wymaga_kwoty_wspolnikom": "predykat formy prawnej dla kwoty wspólnikom: nic nie czyta z bazy ani nie zapisuje",
    "wymagaj_przed_zakonczeniem": (
        "brama daty zakończenia: odmawia wpisowi z datą po dniu zakończenia i sama niczego nie "
        "zapisuje; wołający sprawdzają ją przed zapisem KPiR, a `wymagaj_kpir` stoi obok"
    ),
    "powod_po_zakonczeniu": "odczyt: zdanie, dlaczego wpis po dniu zakończenia nie wejdzie do księgi; nic nie zapisuje",
    "blokady_zamkniecia_miesiaca": "odczyt — lista przeszkód, nic nie zapisuje",
    "powod_trwania_roku": "odczyt: zdanie, dlaczego rok jeszcze trwa, z daty i konfiguracji; nic nie zapisuje",
    "dane_zamkniec": "odczyt dla ekranu i CLI",
    "sprawdz_ciaglosc_remanentow": "odczyt — kontrola spójności, nic nie zapisuje",
    "eksportuj_remanenty": "zrzut istniejących wierszy do dane/eksport/",
    "eksportuj_ksiege": (
        "zrzut istniejących wierszy KPiR do dane/eksport/, nic nie księguje; bramę toru w CLI stawia "
        "`_brama_ksiege_kpir`"
    ),
    "dni_spisow_zakonczenia": (
        "odczyt dni spisu zakończenia z configu i wpisu przekształcenia, nic nie zapisuje; blokada przycisku "
        "remanentu na 31.12 czyta je przed zapisem, a sam zapis odmawia przez `wymagaj_ksiege_podatkowej`"
    ),
    "blokada_remanentu_koncowego": (
        "odczyt: zdanie, dlaczego remanentu końcowego nie da się zapisać na 31.12 (data w przyszłości albo odmowa "
        "`kpir.zamkniecie_roku.odmowa_remanentu_koncowego_na_31_12`), nic nie zapisuje; ekran Zamknięcia czyta je, "
        "żeby gasić przycisk, a zapis odmawia tym samym kryterium"
    ),
    "eksportuj_srodki_trwale": (
        "zrzut EWIDENCJI ŚRODKÓW TRWAŁYCH, która jest jedna dla obu form "
        "prawnych (patrz `_PODPOLECENIA_SRODEK_TRWALY_POZA_BRAMA` w `__main__`)"
    ),
    "eksportuj_zamkniecia": "zrzut istniejących wierszy do dane/eksport/",
    "przyjmij_srodek_trwaly_i_eksportuj": (
        "ewidencja środków trwałych jest wspólna: spółka wprowadza tą drogą "
        "majątek, żeby mieć co amortyzować bilansowo"
    ),
    "uzupelnij_dane_jpk_st_i_eksportuj": (
        "uzupełnia kartotekę środka trwałego — ta sama ewidencja wspólna"
    ),
    "opis_kosztu_zakupu": "czysta funkcja: zdanie o koszcie z wyniku, nic nie czyta ani nie zapisuje",
    "samochod_zakupu_z_pol": (
        "czysta funkcja: składa dane limitu samochodu (pkt 46, 46a, 47) z pól formularza, nic nie czyta ani nie zapisuje"
    ),
    "leasing_samochodu_z_pol": (
        "czysta funkcja: składa dane limitu leasingu z pól formularza, nic nie czyta ani nie zapisuje"
    ),
    "zakupy_bez_przyjetego_srodka": (
        "odczyt skrzynki: zakupy powyżej progu bez powiązanego środka, nic nie zapisuje"
    ),
    "czy_zakup_srodkiem": "odczyt flagi środka z rejestru VAT i decyzji dziennika; nic nie zapisuje",
    "wartosc_zakupu_jako_srodka": (
        "odczyt: netto plus VAT nieodliczony z rejestru, minimum wartości środka przy przyjęciu; nic nie zapisuje"
    ),
    "oznacz_zakup_jako_nie_srodek": (
        "zapis tylko do dziennika (zakup_nie_srodek), koszt w KPiR nie zmienia się; nie księguje"
    ),
    "podpowiedz_reguly_zakupu": (
        "odczyt reguły podpowiadanej przy księgowaniu — reguła nigdy nie "
        "księguje sama, więc spółce nie ma co odmawiać"
    ),
    "propozycje_regul_zakupu": "odczyt propozycji reguł — licznik decyzji, nic nie zapisuje",
    "reguly_zakupow": "odczyt listy reguł księgowania zakupu — nic nie zapisuje",
    "zakupy_do_ksiegowania": "odczyt zakupów niezaksięgowanych z flagą reprezentacji, nic nie zapisuje",
    "zmien_stawke_roku": (
        "stawka na rok (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT) jest wspólna dla obu torów: "
        "sama wybiera KPiR albo księgi po formie prawnej, więc spółka nie jest odmawiana"
    ),
    "koniec_dzialalnosci_w_roku": (
        "odczyt dnia zakończenia działalności w roku z configu i wpisu przekształcenia, nic nie zapisuje; "
        "jedno źródło dla zamknięcia roku, tak jak `dni_spisow_zakonczenia`"
    ),
    "koniec_roku_podatkowego": (
        "odczyt: ostatni dzień, po którym rok wolno zamknąć (dzień z `koniec_dzialalnosci_w_roku` albo 31.12); "
        "nic nie zapisuje"
    ),
    "limit_kosztu_zakupu_nowego": (
        "czysta funkcja: liczy limit i rodzaj kosztu zakupu z podanych pól, nic nie czyta ani nie zapisuje; "
        "spółka do niej nie dochodzi, bo wołający odmawia jej wcześniej: zakupy zagraniczne przez "
        "`wymagaj_ksiege_podatkowej`, a księgowanie zakupu przez bramę KPiR"
    ),
}

#: Funkcje `uslugi.faktury` pod bramą — 7, wszystkie z toru KPiR.
_R8_FAKTURY_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    "dokoncz_ksiegowanie": lambda cfg, conn: uslugi_faktury.dokoncz_ksiegowanie(
        cfg, conn, 1, kontekst=kontekst_testowy("reguła 8 faktury")
    ),
    "zaksieguj_wykonanie_zaliczki": lambda cfg, conn: uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (1,), data_wykonania=date(2027, 1, 31), kontekst=kontekst_testowy("reguła 8 faktury")
    ),
    "cofnij_wykonanie_zaliczki": lambda cfg, conn: uslugi_faktury.cofnij_wykonanie_zaliczki(
        cfg, conn, 1, "reguła 8", kontekst=kontekst_testowy("reguła 8 faktury")
    ),
    "koryguj_i_zaksieguj": lambda cfg, conn: uslugi_faktury.koryguj_i_zaksieguj(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 faktury"),
        numer_korygowanej="FV/2027/1",
        nowe_netto={1: Decimal("1.00")},
        przyczyna="reguła 8",
        typ_korekty=1,
        data_wystawienia=date(2027, 1, 31),
        dzisiaj=date(2027, 1, 31),
    ),
    "sprawdz_przed_numerem": lambda cfg, conn: uslugi_faktury.sprawdz_przed_numerem(
        cfg, conn, rok=2027, nabywca_nip=NIP_TESTOWY, potwierdzono_9a=False, tryb="online", srodowisko=None
    ),
    "wiersze_roku_z_brakami": lambda cfg, conn: uslugi_faktury.wiersze_roku_z_brakami(
        cfg, conn, 2027
    ),
    "wystaw_i_zaksieguj": lambda cfg, conn: uslugi_faktury.wystaw_i_zaksieguj(
        cfg,
        conn,
        lambda numer: None,  # type: ignore[arg-type,return-value]
        kontekst=kontekst_testowy("reguła 8 faktury"),
        rok=2027,
        nabywca_nip=NIP_TESTOWY,
    ),
}

#: Funkcje `uslugi.faktury` BEZ bramy, z powodem.
_R8_FAKTURY_BEZ_BRAMY: dict[str, str] = {
    "faktura_po_numerze": "odczyt id po numerze — wspólny dla obu torów",
    "niezaksiegowane": (
        "odczyt listy faktur bez wpisu KPiR; tor ksiąg ma własne lustro w "
        "`uslugi.ksiegi_dokumenty.niezaksiegowane_w_ksiegach`"
    ),
    "ryczalt_bez_ewidencji": (
        "odczyt faktur bez przychodu w ewidencji ryczałtu; tylko kontrola miesiąca, bez zapisu i bez bramy toru"
    ),
    "podglad_cofniecia_wykonania": "odczyt bez zapisu przed cofnięciem wykonania zaliczki; brama toru stoi przy zapisie",
    "odrzucone": "odczyt faktur odrzuconych przez KSeF — niezależny od formy",
    "wycofaj_ujecie_odrzuconej_dosylki": (
        "storno ujęcia JDG po odrzuceniu przez KSeF, wołane z `uslugi.ksef` dopiero PO zapisie odrzucenia "
        "(krok nieodwracalny już za nami); odmowa storna wraca wynikiem dosyłki (`storno_nieudane`), a nie bramą"
    ),
    "odepnij_zastepowana_od_szkicu": (
        "zdejmuje ze szkicu wskazanie zastępowanej faktury; nie dotyka KPiR ani ksiąg, a szkic i numer są "
        "wspólne dla obu torów"
    ),
    "ustaw_rodzaj_zal15": (
        "oznacza pozycję z załącznika nr 15 jako towar albo usługę na wystawionej fakturze: flaga progu JPK_V7K "
        "(VAT), wspólna dla obu form; nie dotyka KPiR ani ksiąg, więc bramy toru nie ma"
    ),
    "odswiez_wizualizacje": "PDF faktury; wystawienie jest wspólne dla obu form",
    "zaksieguj_przychod_z_faktury": (
        "krok WEWNĘTRZNY kompozycji `wystaw_i_zaksieguj`, która bramę ma; "
        "osobna brama tutaj byłaby drugą odmową o tym samym"
    ),
    "zaliczka_z_napisow": (
        "parsowanie kwoty, stawki i daty zaliczki z napisów formularza (bez zapisu); "
        "brama toru stoi przy wystawieniu ZAL (`wystaw_zaliczke_lub_rozliczenie`)"
    ),
    "zaliczki_do_rozliczenia": (
        "odczyt zaliczek ZAL do rozliczenia fakturą ROZ, bez zapisu i bez wpływu "
        "na KPiR; brama stoi przy wystawieniu ROZ (`wystaw`)"
    ),
    "zaliczki_z_przychodem": (
        "odczyt zaliczek z przychodem w KPiR, których cofnięcie wykonania jest możliwe; bez zapisu, bez bramy toru, "
        "odmowę cofnięcia wydaje `cofnij_wykonanie_zaliczki`"
    ),
    "zaliczki_nierozliczone": (
        "odczyt informacyjny zaliczek bez wpisu KPiR, bez zapisu; CLI pokazuje go tylko na torze "
        "KPiR (`faktury niezaksiegowane`), a na księgach spółki nie woła go nikt"
    ),
    "sprawdz_zaliczki_przed_numerem": (
        "odmowy ZAL i ROZ przed kolejką, tylko odczyt bez numeru; brama toru stoi przy wystawieniu "
        "(`wystaw_zaliczke_lub_rozliczenie`), a tu te same odmowy co w `wystaw`"
    ),
    "nie_dokonczono_po_wysylce": (
        "zapis zdania i śladu PO wysyłce do KSeF (faktura już w KSeF); nie odmawia przed krokiem nieodwracalnym"
    ),
    "zastrzezenie_po_wysylce": "czysty odczyt wyniku po wysyłce: zdanie dla właściciela, bez zapisu",
    "odswiez_pdf_po_zatwierdzeniu": (
        "PDF po zatwierdzonym zapisie; błąd PDF-u wraca jako powód, nie jako odmowa przed KSeF"
    ),
    "faktura_do_domkniecia_po_zatwierdzeniu": (
        "odczyt z dziennika, czy po zatwierdzeniu zostało coś do domknięcia; bez zapisu i bez wysyłki"
    ),
    "braki_po_zatwierdzeniu": (
        "odczyt z dziennika, które faktury czekają na PDF albo eksport, do listy braków; bez zapisu i bez "
        "wysyłki, wspólny dla obu torów"
    ),
    "ponow_wysylke_zapisanej": (
        "wspólna dla obu torów: wysyła zapisaną treść, a kontrole rozgałęziają się w usłudze (JDG: KPiR i zamknięty "
        "JPK; spółka: dekret), bez odmowy spółce; brama toru nie stoi w tej funkcji"
    ),
    "podsumowanie_ponowienia": (
        "odczyt przed ponowieniem: numer, środowisko próby, P_1 i flaga formy zapłaty z zapisanej treści; "
        "nic nie zapisuje i nie wysyła, więc bramy toru nie ma"
    ),
    "certyfikat_kod_ii_przy_wystawieniu": (
        "odczyt certyfikatu KOD II przy wystawieniu; brak certyfikatu nie zatrzymuje faktury, wołają ją oba "
        "tory ksiąg, JDG i spnółka"
    ),
    "tresc_wystawienia": (
        "składa zdanie po wystawieniu (numer, status, numer KSeF albo brak z powodem) dla okna, strony i CLI; "
        "czysta funkcja bez zapisu i bez bramy, a status `wyslana` nie może być opisany jako tryb offline"
    ),
}


def _publiczne(modul) -> set[str]:
    return {
        nazwa
        for nazwa, obiekt in inspect.getmembers(modul, inspect.isfunction)
        if not nazwa.startswith("_") and obiekt.__module__ == modul.__name__
    }


@pytest.mark.parametrize("nazwa", sorted(_R8_KPIR_POD_BRAMA))
def test_regula_8_kpir_pod_brama_odmawia_spolce(nazwa, spolka_r8):
    """19 funkcji `uslugi.kpir` ODMAWIA spółce — w usłudze, nie w
    dyspozytorze — i nie zostawia po sobie ani jednego wiersza.

    `match` mierzy AKAPIT „CO ZROBIĆ" odmowy (`uslugi/kpir.py:79`), a nie
    sam typ wyjątku: do nie sprawdzał go ŻADEN test 
    B), więc wykreślenie drogi wyjścia z komunikatu —
    jedynego zdania, które mówi właścicielowi spółki, czym zastąpić
    odmówione polecenie — przeszłoby przez bramkę niezauważone."""
    cfg, conn = spolka_r8
    przed = _stan_bazy(conn)

    with pytest.raises(
        KonfiguracjaError, match=r"ksiegi dekret sprzedaz"
    ):
        _R8_KPIR_POD_BRAMA[nazwa](cfg, conn)

    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła, ale ZMIENIŁA stan bazy — brama musi paść "
        "PRZED jakimkolwiek zapisem."
    )


@pytest.mark.parametrize("nazwa", sorted(_R8_FAKTURY_POD_BRAMA))
def test_regula_8_faktury_pod_brama_odmawia_spolce(nazwa, spolka_r8):
    """6 funkcji `uslugi.faktury` ODMAWIAJĄ spółce. To jest ta sama
    brama i ten sam dowód, co wyżej — osobny test, bo osobny moduł i
    osobna lista zupełności."""
    cfg, conn = spolka_r8
    przed = _stan_bazy(conn)

    with pytest.raises(KonfiguracjaError):
        _R8_FAKTURY_POD_BRAMA[nazwa](cfg, conn)

    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła, ale ZMIENIŁA stan bazy — brama musi paść "
        "PRZED jakimkolwiek zapisem."
    )


#: Nazwy bram reguły 8 w źródle funkcji. `wymagaj_kpir` (PIT) i `wymagaj_ksiege_podatkowej`
#: (KPiR) stoją w `uslugi.kpir`, a `_wymagaj_kpir` to brama toru KPiR w `uslugi.faktury` i
#: `uslugi.czynnosci_cywilnoprawne`. Wszystkie trzy są sprawdzane: każda może zostać
#: dopisana do funkcji „bez bramy”.
_NAZWY_BRAM_R8: tuple[str, ...] = ("wymagaj_kpir(", "wymagaj_ksiege_podatkowej(", "_wymagaj_kpir(")

#: Funkcje, które SAME są bramami (ich `def` zawiera nazwę), więc nie podlegają sprawdzeniu.
_FUNKCJE_BRAM_R8 = frozenset({"wymagaj_kpir", "wymagaj_ksiege_podatkowej"})


def _wola_bramy_r8(zrodlo: str) -> list[str]:
    return [brama for brama in _NAZWY_BRAM_R8 if brama in zrodlo]


@pytest.mark.parametrize(
    ("modul", "bez_bramy"),
    [
        (uslugi_kpir, _R8_KPIR_BEZ_BRAMY),
        (uslugi_faktury, _R8_FAKTURY_BEZ_BRAMY),
    ],
    ids=["uslugi.kpir", "uslugi.faktury"],
)
def test_regula_8_funkcje_bez_bramy_naprawde_jej_nie_maja(modul, bez_bramy):
    """Druga strona listy: funkcja opisana jako „bez bramy” ma jej
    NAPRAWDĘ nie mieć. Bez tej asercji lista degenerowałaby się do
    komentarza — dopisanie bramy do funkcji wspólnej (np. do eksportu
    ewidencji środków trwałych, którą spółka realnie prowadzi) przeszłoby
    niezauważone. Sprawdzane są wszystkie nazwy bram, także PIT-owa `wymagaj_kpir(`."""
    for nazwa in sorted(bez_bramy):
        if nazwa in _FUNKCJE_BRAM_R8:
            continue
        zrodlo = inspect.getsource(getattr(modul, nazwa))
        wola = _wola_bramy_r8(zrodlo)
        assert not wola, (
            f"`{modul.__name__}.{nazwa}` jest opisana jako funkcja BEZ bramy "
            f"(powód: {bez_bramy[nazwa]}), a woła {wola}. Jedno z "
            "dwojga jest nieaktualne — rozstrzygnij, które, zamiast poprawiać "
            "test."
        )


@pytest.mark.parametrize(
    "zrodlo, oczekiwana",
    [
        ("    wymagaj_kpir(cfg)\n", "wymagaj_kpir("),
        ("    wymagaj_ksiege_podatkowej(cfg)\n", "wymagaj_ksiege_podatkowej("),
        ("    _wymagaj_kpir(cfg)\n", "_wymagaj_kpir("),
    ],
)
def test_wykrywanie_bramy_r8_widzi_kazda_nazwe(zrodlo, oczekiwana):
    """Detektor widzi każdą z trzech nazw. Sam napis `wymagaj_kpir(` z PIT-owej bramy
    nie był sprawdzany przez starą listę, więc ten przypadek jest tu wprost."""
    assert oczekiwana in _wola_bramy_r8(zrodlo)


@pytest.mark.parametrize(
    ("modul", "pod_brama", "bez_bramy"),
    [
        (uslugi_kpir, _R8_KPIR_POD_BRAMA, _R8_KPIR_BEZ_BRAMY),
        (uslugi_faktury, _R8_FAKTURY_POD_BRAMA, _R8_FAKTURY_BEZ_BRAMY),
    ],
    ids=["uslugi.kpir", "uslugi.faktury"],
)
def test_regula_8_listy_wyczerpuja_publiczne_funkcje(modul, pod_brama, bez_bramy):
    """Asercja ZUPEŁNOŚCI — ta sama, co dla `uslugi.podatki`: nowa funkcja
    publiczna musi trafić do jednej z dwóch list, z powodem."""
    publiczne = _publiczne(modul)
    opisane = set(pod_brama) | set(bez_bramy)

    assert publiczne == opisane, (
        f"Rozjazd list reguły 8 z modułem `{modul.__name__}`:\n"
        f"  bez przypisania (dopisz do jednej z list, z powodem): "
        f"{sorted(publiczne - opisane)}\n"
        f"  na liście, a nie ma ich w module (wykreśl): {sorted(opisane - publiczne)}"
    )


# ---------------------------------------------------------------------
# Reguła 9: każde podpolecenie CLI ma gałąź w
# dyspozytorze
#
# Luka: `test_architektura.py` nie pilnował listy
# grup i podpoleceń wiersza poleceń. Parser buduje się w `_uruchom`
# jednym ciągiem `add_parser`, a dyspozytor rozgałęzia się osobno,
# porównaniami `args.<dest> == "<nazwa>"` — dwa niezależne miejsca, więc
# podpolecenie dopisane tylko do parsera wchodzi do `--help`, a
# uruchomione kończy się cicho kodem 0 bez żadnego skutku. Dokładnie ten
# kształt błędu (obietnica w interfejsie bez wykonania) opisuje reguła
# twarda 3 z README.md: „status na ekranie to DEKLARACJA, nie dowód”.
#
# Analiza jest STATYCZNA (AST `__main__.py`), bo uruchomienie wszystkich
# podpoleceń wymagałoby kompletu danych każdego z nich.
# ---------------------------------------------------------------------


def _drzewo_main() -> ast.Module:
    from eliczydlo import __main__ as modul_main

    return ast.parse(Path(modul_main.__file__).read_bytes().decode("utf-8"))


def _dest_subparserow(drzewo: ast.Module) -> dict[str, set[str]]:
    """Nazwa zmiennej albo PARAMETRU trzymającego subparsery -> `dest`.

    Dwa źródła, oba zmierzone na `__main__.py`, nie założone:

    1. `X_sub = Y.add_subparsers(dest="Z")` — przypisanie do gołej nazwy;
    2. `pomocnik(Y.add_subparsers(dest="Z"), …)` — subparsery przekazane
       INLINE do funkcji pomocniczej, która woła na nich `add_parser`.
       Tak wchodzi do programu grupa `srodki-trwale`
       (`_dodaj_podpolecenia_srodkow_trwalych`, dwa wywołania) i tak
       SZEŚĆ podpoleceń było dla reguły 9 niewidocznych:
       

    Wartością jest ZBIÓR, a nie pojedynczy napis: ten sam parametr może
    dostać subparsery o dwóch różnych `dest` z dwóch wywołań. Zlanie ich
    w jedną wartość ukryłoby połowę podpoleceń — a to jest dokładnie ten
    rodzaj cichej straty, przed którym ta reguła ma bronić."""
    dest_nazwy: dict[str, set[str]] = {}

    def dest_wywolania(wezel: ast.expr) -> str | None:
        if not isinstance(wezel, ast.Call):
            return None
        funkcja = wezel.func
        if not (
            isinstance(funkcja, ast.Attribute) and funkcja.attr == "add_subparsers"
        ):
            return None
        for slowo in wezel.keywords:
            if slowo.arg == "dest" and isinstance(slowo.value, ast.Constant):
                return str(slowo.value.value)
        return None

    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.Assign) and len(wezel.targets) == 1:
            cel = wezel.targets[0]
            dest = dest_wywolania(wezel.value)
            if isinstance(cel, ast.Name) and dest is not None:
                dest_nazwy.setdefault(cel.id, set()).add(dest)

    funkcje = {
        wezel.name: wezel
        for wezel in ast.walk(drzewo)
        if isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.Call) or not isinstance(wezel.func, ast.Name):
            continue
        wolana = funkcje.get(wezel.func.id)
        if wolana is None:
            continue
        parametry = [a.arg for a in wolana.args.posonlyargs + wolana.args.args]
        for i, argument in enumerate(wezel.args):
            dest = dest_wywolania(argument)
            if dest is not None and i < len(parametry):
                dest_nazwy.setdefault(parametry[i], set()).add(dest)
        nazwane = {a.arg for a in wolana.args.kwonlyargs} | set(parametry)
        for slowo in wezel.keywords:
            dest = dest_wywolania(slowo.value)
            if dest is not None and slowo.arg in nazwane:
                dest_nazwy.setdefault(str(slowo.arg), set()).add(dest)
    return dest_nazwy


def _podpolecenia_parsera(
    drzewo: ast.Module,
) -> tuple[set[tuple[str, str]], tuple[int, ...]]:
    """Pary (`dest` podparsera, nazwa podpolecenia) oraz linie tych
    wywołań `add_parser`, których NIE dało się przypisać do żadnego
    `dest`.

    Druga część zwracanej pary jest po to, żeby test mógł policzyć
    wykryte `add_parser` i porównać z liczbą wszystkich w AST: reguła,
    która czegoś nie widzi, milczy tak samo jak reguła, która przechodzi."""
    dest_nazwy = _dest_subparserow(drzewo)

    pary: set[tuple[str, str]] = set()
    nierozpoznane: list[int] = []
    for wezel in ast.walk(drzewo):
        if not isinstance(wezel, ast.Call):
            continue
        funkcja = wezel.func
        if not (isinstance(funkcja, ast.Attribute) and funkcja.attr == "add_parser"):
            continue
        nazwy = (
            dest_nazwy.get(funkcja.value.id, set())
            if isinstance(funkcja.value, ast.Name)
            else set()
        )
        pierwszy = wezel.args[0] if wezel.args else None
        if not nazwy or not isinstance(pierwszy, ast.Constant):
            nierozpoznane.append(wezel.lineno)
            continue
        for dest in nazwy:
            pary.add((dest, str(pierwszy.value)))
    return pary, tuple(sorted(nierozpoznane))


def _liczba_add_parser(drzewo: ast.Module) -> int:
    """Wszystkie wywołania `.add_parser` w module — licznik odniesienia
    dla `_podpolecenia_parsera`."""
    return sum(
        1
        for wezel in ast.walk(drzewo)
        if isinstance(wezel, ast.Call)
        and isinstance(wezel.func, ast.Attribute)
        and wezel.func.attr == "add_parser"
    )


#: Funkcje, którym `_uruchom` oddaje rozgałęzienie CAŁEJ grupy, z
#: powodem. Lista jest imienna, bo „funkcja wołana przez `_uruchom`" to
#: sto z górą funkcji poleceń — a każda z nich czyta `args`, więc
#: porównanie w dowolnej z nich zaspokajałoby regułę 9 zamiast
#: dyspozytora. Zupełności listy pilnuje sama reguła 9: dyspozytor
#: przeniesiony do funkcji spoza niej czerwieni się jako komplet
#: osieroconych podpoleceń tej grupy, nie jako cichy brak.
_DYSPOZYTORY_GRUP: dict[str, str] = {
    "_polecenie_sytuacje": (
        "grupa `sytuacje` (lista, pokaz): `_uruchom` oddaje jej rozgałęzienie całej tej funkcji: porównania "
        "`args.sytuacje_polecenie` stoją w niej, dokładnie jak w `_polecenie_sprawy`."
    ),
    "_polecenie_sprawy": (
        "grupa `sprawy` (lista): `_uruchom` oddaje jej rozgałęzienie całej tej funkcji: porównanie "
        "`args.sprawy_polecenie` stoi w niej, dokładnie jak w `_polecenie_ordynacja`."
    ),
    "_polecenie_ordynacja": (
        "grupa `ordynacja` (pelnomocnictwo, interpretacja, pismo, mdr): `_uruchom` oddaje jej "
        "rozgałęzienie całej tej funkcji: porównania `args.<grupa>_polecenie` stoją w niej, "
        "dokładnie jak w `_polecenie_vat_ue`."
    ),
    "_dyspozytor_srodkow_trwalych": (
        "grupa `srodki-trwale` i jej alias `kpir srodek-trwaly` — jedna "
        "droga wołana z dwóch miejsc "
    ),
    "_polecenie_vat_ue": (
        "grupa `vat-ue` — `_uruchom` oddaje jej rozgałęzienie całej tej "
        "funkcji: porównania `args.vat_ue_polecenie` stoją w niej "
        "(generuj, zloz, lista, posrednik), dokładnie jak w "
        "`_dyspozytor_srodkow_trwalych`."
    ),
    "_polecenie_oss": (
        "grupa `oss`: `main` oddaje jej rozgałęzienie całej tej funkcji: porównania "
        "`args.oss_polecenie` stoją w niej (stan, zarejestruj, kurs-ebc, deklaracja, zloz)."
    ),
    "_polecenie_cit8": (
        "grupa `cit cit8`: `_uruchom` oddaje jej rozgałęzienie całej tej "
        "funkcji: porównania `args.cit8_polecenie` i `args.cit8_strata_polecenie` "
        "stoją w niej (eksport, odpowiedz, odpowiedzi, strata dodaj, strata odlicz)."
    ),
    "_polecenie_estonski": (
        "grupa `estonski` — `_uruchom` oddaje jej rozgałęzienie całej tej funkcji: "
        "porównania `args.estonski_polecenie` i `args.estonski_podstawa_polecenie` "
        "stoją w niej (oswiadczenia, zawiadomienie, status, podstawa, zestawienie, cit8e), "
        "tak jak w `_polecenie_vat_ue`."
    ),
}


def _funkcje_dyspozytora(drzewo: ast.Module) -> list[ast.AST]:
    """`_uruchom` i funkcje z `_DYSPOZYTORY_GRUP`.

    Zawężenie z: `ast.walk` po CAŁYM module liczył także
    porównania spoza dyspozytora — `args.srodek_trwaly == "tak"` w
    `_polecenie_ksiegi_dekret_zakup` jest odczytem ODPOWIEDZI właściciela
    na pytanie „czy to środek trwały", a nie gałęzią wyboru polecenia.
    Reguła, która liczy je razem, odpowiada na pytanie „czy gdziekolwiek
    w pliku stoi takie porównanie", a miała odpowiadać na „czy
    dyspozytor obsługuje to podpolecenie"."""
    funkcje = {
        wezel.name: wezel
        for wezel in ast.walk(drzewo)
        if isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    return [funkcje["_uruchom"], *(funkcje[nazwa] for nazwa in _DYSPOZYTORY_GRUP)]


def _porownania_dyspozytora(drzewo: ast.Module) -> set[tuple[str, str]]:
    """Pary (`dest`, nazwa) z porównań lewej strony z literałem.

    Dyspozytor pisze warunek NA DWA sposoby i oba są tu policzone —
    zmierzone na `__main__.py`, nie założone:

    - `args.<dest> == "<nazwa>"` — grupa, w której podpolecenie zawsze
      jest w przestrzeni nazw (np. `ksiegi`),
    - `getattr(args, "<dest>", None) == "<nazwa>"` — grupa, w której
      atrybutu może nie być wcale (np. `ksef`).

    Liczone są też testy przynależności `in ` / `in {...}`.

    Przeszukiwany jest DYSPOZYTOR, a nie cały moduł — `_funkcje_dyspozytora`
    mówi, co się na niego składa i dlaczego szersze przejście fałszowało
    wynik."""

    def dest_lewej(wezel: ast.expr) -> str | None:
        if (
            isinstance(wezel, ast.Attribute)
            and isinstance(wezel.value, ast.Name)
            and wezel.value.id == "args"
        ):
            return wezel.attr
        if (
            isinstance(wezel, ast.Call)
            and isinstance(wezel.func, ast.Name)
            and wezel.func.id == "getattr"
            and len(wezel.args) >= 2
            and isinstance(wezel.args[0], ast.Name)
            and wezel.args[0].id == "args"
            and isinstance(wezel.args[1], ast.Constant)
        ):
            return str(wezel.args[1].value)
        return None

    pary: set[tuple[str, str]] = set()
    for funkcja in _funkcje_dyspozytora(drzewo):
        for wezel in ast.walk(funkcja):
            if not isinstance(wezel, ast.Compare) or len(wezel.ops) != 1:
                continue
            dest = dest_lewej(wezel.left)
            if dest is None:
                continue
            prawa = wezel.comparators[0]
            if isinstance(wezel.ops[0], ast.Eq) and isinstance(prawa, ast.Constant):
                pary.add((dest, str(prawa.value)))
            elif isinstance(wezel.ops[0], ast.In) and isinstance(
                prawa, (ast.Tuple, ast.List, ast.Set)
            ):
                for element in prawa.elts:
                    if isinstance(element, ast.Constant):
                        pary.add((dest, str(element.value)))
    return pary


#: Podpolecenia świadomie bez własnej gałęzi `==` w dyspozytorze, z
#: powodem. Lista jest imienna — wyjątek bez powodu jest tym samym, co
#: brak testu.
_CLI_BEZ_GALEZI: dict[tuple[str, str], str] = {}


def test_regula_9_widzi_wszystkie_add_parser_modulu():
    """Reguła 9 ma WIDZIEĆ każde `add_parser` w `__main__.py`.

    Bez tej asercji reguła milczy dwuznacznie: „żadne podpolecenie nie
    jest osierocone" znaczy to samo, co „nie zauważyłem połowy
    podpoleceń". Tak było do — sześć podpoleceń grupy
    `srodki-trwale` (subparsery przekazane inline do funkcji
    pomocniczej) nie trafiało do analizy wcale, czyli dokładnie te,
    które dołożyła."""
    drzewo = _drzewo_main()
    pary, nierozpoznane = _podpolecenia_parsera(drzewo)
    wszystkich = _liczba_add_parser(drzewo)

    assert not nierozpoznane, (
        f"Reguła 9 nie rozwiązała `dest` dla {len(nierozpoznane)} z "
        f"{wszystkich} wywołań `add_parser` w `__main__.py` — linie: "
        + ", ".join(str(nr) for nr in nierozpoznane)
        + ". Te podpolecenia są dla tej reguły niewidoczne, więc brak "
        "gałęzi w dyspozytorze przeszedłby niezauważony."
    )
    assert len(pary) == wszystkich, (
        f"Wykryto {len(pary)} par (dest, podpolecenie) przy {wszystkich} "
        "wywołaniach `add_parser` — dwa podpolecenia o tej samej nazwie pod "
        "tym samym `dest` zlewają się w jedną parę i jedno z nich jest "
        "nieosiągalne."
    )


def test_regula_9_kazde_podpolecenie_cli_ma_galaz_w_dyspozytorze():
    """Każde `add_parser("x")` grupy ma odpowiadające `args.<dest> == "x"`
    w dyspozytorze `_uruchom`.

    Test mierzy TEKST `__main__.py`, więc nie odpowiada na pytanie, czy
    gałąź robi to, co obiecuje — odpowiada na węższe i sprawdzalne: czy
    w ogóle istnieje. Podpolecenie dopisane wyłącznie do parsera wychodzi
    z `main` kodem 0, nie zrobiwszy nic, i żaden inny test tego nie
    widzi."""
    drzewo = _drzewo_main()
    z_parsera, _ = _podpolecenia_parsera(drzewo)
    z_dyspozytora = _porownania_dyspozytora(drzewo)

    assert z_parsera, "AST nie znalazł ani jednego `add_parser` — test się zepsuł"

    bez_galezi = {
        para for para in z_parsera - z_dyspozytora if para not in _CLI_BEZ_GALEZI
    }
    assert not bez_galezi, (
        "Podpolecenia widoczne w `--help`, których dyspozytor nie obsługuje "
        "(polecenie kończy się kodem 0 i NIE ROBI NIC):\n  "
        + "\n  ".join(f"args.{dest} == {nazwa!r}" for dest, nazwa in sorted(bez_galezi))
    )


# ---------------------------------------------------------------------
# Reguła 10: JEDEN predykat toru księgowego w całym oknie
#
# Dopisane na KOŃCU pliku —
# gałąź CLI zmienia w tym samym czasie regułę 9 w środku pliku, a dwie
# zmiany w rozłącznych miejscach scalają się bez konfliktu.
# ---------------------------------------------------------------------

#: Pliki `gui/**`, którym WOLNO porównywać `rodzaj_ksiegi` — każdy
#: z powodem. Lista imienna: wyjątek bez powodu jest tym samym, co brak
#: testu (ten sam wzorzec, co `_CLI_BEZ_GALEZI` wyżej).
_GUI_WOLNO_PYTAC_O_RODZAJ_KSIEGI: dict[str, str] = {
    "gui/okno_glowne.py": (
        "Nawigacja. `rodzaj_ksiegi` jest tu cechą KSIĘGI, nie toru "
        "księgowania: `grupy_nawigacji`/`cele_skrzynki` decydują, które "
        "ekrany w ogóle istnieją dla tego podmiotu. Odczyt jest JEDEN "
        "(`self._rodzaj_ksiegi = cfg.rodzaj_ksiegi` w `__init__`) i to on "
        "ma zostać jedynym miejscem tej odmowy."
    ),
    "gui/screens/pulpit.py": (
        "Etykieta karty luk (Miesiace bez dekretow kontra bez wpisow) "
        "z `DanePulpitu.rodzaj_ksiegi`, czyli z ODPOWIEDZI warstwy usług, "
        "nie z `cfg`. Ekran nie wybiera tu toru — nazywa księgę, którą "
        "usługa już policzyła."
    ),
}


def _porownania_rodzaju_ksiegi(drzewo: ast.Module) -> list[int]:
    """Numery linii porównań, których jednym z operandów jest atrybut
    `rodzaj_ksiegi` albo `_rodzaj_ksiegi`.

    Atrybut, nie goła nazwa: `grupy_nawigacji(rodzaj_ksiegi)` porównuje
    swój PARAMETR i jest legalnym odczytem nawigacji, a nie pytaniem
    okna o tor. Alias pod prywatną nazwą (`self._rodzaj_ksiegi`) jest
    łapany razem z jawnym `cfg.rodzaj_ksiegi`, żeby reguły nie dało się
    obejść jednym przypisaniem."""
    interesujace = {"rodzaj_ksiegi", "_rodzaj_ksiegi"}
    linie = []
    for node in ast.walk(drzewo):
        if not isinstance(node, ast.Compare):
            continue
        operandy = [node.left, *node.comparators]
        if any(
            isinstance(o, ast.Attribute) and o.attr in interesujace for o in operandy
        ):
            linie.append(node.lineno)
    return linie


def test_regula_10_okno_pyta_o_tor_jednym_predykatem():
    """Reguła 10: `gui/**` NIE rozstrzyga toru księgowego porównaniem
    `rodzaj_ksiegi` — pyta `uslugi.ksiegi_dokumenty
    .prowadzi_ksiegi_handlowe(cfg)`.

    Powód jest zmierzony, nie estetyczny:
    `Konfiguracja.rodzaj_ksiegi` ODMAWIA (`KonfiguracjaError`) na
    configu sprzed pola `[firma] forma_prawna`, a
    `prowadzi_ksiegi_handlowe` czyta surowy słownik i zwraca dla niego
    `False`. Pięć ekranów pytało jednym sposobem, adaptery drugim, więc
    dla tego samego podmiotu ekran mówił „księgi", a adapter szedł
    w KPiR — albo ekran wywracał się na wyjątku tam, gdzie adapter
    spokojnie działał.

    MUTACJA-DOWOD: przywróć `cfg.rodzaj_ksiegi == "ksiegi_handlowe"`
    w `gui/screens/faktury_sprzedaz.py` — ten test wskazuje plik
    i linię.

    Obecnie reguła obejmuje też `klienci/**`.
    MUTACJA-DOWOD: dopisz porównanie `cfg.rodzaj_ksiegi ==
    "ksiegi_handlowe"` w dowolnym adapterze `klienci/polecenia.py` — ten
    test wskazuje plik i linię, pozostałe reguły milczą."""
    naruszenia = []
    for sciezka in [*_wszystkie_pliki_py(GUI_ROOT), *_wszystkie_pliki_py(KLIENCI_ROOT)]:
        wzgledna = sciezka.relative_to(PACKAGE_ROOT).as_posix()
        if wzgledna in _GUI_WOLNO_PYTAC_O_RODZAJ_KSIEGI:
            continue
        for linia in _porownania_rodzaju_ksiegi(_parsuj(sciezka)):
            naruszenia.append(f"{wzgledna}:{linia}")

    assert not naruszenia, (
        "Okno rozstrzyga tor księgowy porównaniem `rodzaj_ksiegi` zamiast "
        "pytać `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)`:\n  "
        + "\n  ".join(sorted(naruszenia))
        + "\n(Wyjątki nazwane w `_GUI_WOLNO_PYTAC_O_RODZAJ_KSIEGI`.)"
    )


def test_regula_10_wyjatki_gui_naprawde_pytaja_o_rodzaj_ksiegi():
    """Druga strona listy imiennej: wpis, którego plik już o
    `rodzaj_ksiegi` nie pyta, jest martwym pozwoleniem i ma zniknąć —
    inaczej lista rośnie o wyjątki, których nikt nie odwołał."""
    martwe = []
    for wzgledna in _GUI_WOLNO_PYTAC_O_RODZAJ_KSIEGI:
        sciezka = PACKAGE_ROOT / wzgledna
        assert sciezka.is_file(), f"wyjątek wskazuje nieistniejący plik: {wzgledna}"
        if not _porownania_rodzaju_ksiegi(_parsuj(sciezka)):
            martwe.append(wzgledna)

    assert not martwe, (
        "Wyjątki w `_GUI_WOLNO_PYTAC_O_RODZAJ_KSIEGI` bez ani jednego "
        f"porównania — usuń je z listy: {martwe}"
    )


# ---------------------------------------------------------------------
# Zupełność listy rozgałęzień w `klienci/polecenia.py`
# ---------------------------------------------------------------------

#: Adaptery `klienci/polecenia.py`, którym WOLNO wybrać tor księgowy —
#: nagłówek tamtego modułu wymienia dokładnie te szesnaście, z numerami.
#: Ta asercja pilnuje, żeby lista i kod nie rozjechały się po cichu.
_POLECENIA_Z_ROZGALEZIENIEM_TORU: frozenset[str] = frozenset(
    {
        "pobierz_faktury_sprzedazy",
        "dokoncz_ksiegowanie",
        "wystaw_fakture",
        "zaksieguj_odpis",
        "domknij_miesiac",
        "wznow_plan_faktury",
        "wystaw_fakture_z_planu",
        "wystaw_zaliczke_lub_rozliczenie",
        "koryguj_fakture",
        "pobierz_zrodla_wyliczen",
        "lista_interpretacji",
        "zapisz_zmiane_interpretacji",
        "sprawdz_zaliczke_z_formularza",
        "_odmow_9a_w_spolce",
        "pobierz_plan_odpisow",
        "stornuj_odpis",
    }
)


def _adaptery_pytajace_o_tor(drzewo: ast.Module) -> set[str]:
    """Funkcje `klienci/polecenia.py`, które wołają
    `prowadzi_ksiegi_handlowe`. Funkcje zagnieżdżone liczą się do
    funkcji zewnętrznej — rozgałęzienie schowane w domknięciu jest tym
    samym rozgałęzieniem."""
    znalezione = set()
    for node in ast.walk(drzewo):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for wewnetrzny in ast.walk(node):
            if not isinstance(wewnetrzny, ast.Call):
                continue
            cel = wewnetrzny.func
            nazwa = (
                cel.attr
                if isinstance(cel, ast.Attribute)
                else cel.id
                if isinstance(cel, ast.Name)
                else ""
            )
            if nazwa == "prowadzi_ksiegi_handlowe":
                znalezione.add(node.name)
                break
    return znalezione


def test_lista_rozgalezien_w_poleceniach_okna_jest_zupelna():
    """Zupełność w OBIE strony: żaden adapter nie wybiera toru poza
    listą, i żaden wpis listy nie jest martwy.

    `klienci/polecenia.py` deklaruje w nagłówku „zero decyzji" z szesnastoma
    nazwanymi wyjątkami. Bez tej asercji szósty wyjątek wchodził do
    pliku wraz z jego docstringiem i nikt się o tym nie dowiadywał —
    dokładnie tak powstał rozjazd zmierzony w.

    MUTACJA-DOWOD: dopisz `if uslugi_ksiegi_dokumenty
    .prowadzi_ksiegi_handlowe(cfg):` do dowolnego innego adaptera —
    test wskazuje jego nazwę."""
    sciezka = KLIENCI_ROOT / "polecenia.py"
    znalezione = _adaptery_pytajace_o_tor(_parsuj(sciezka))

    poza_lista = znalezione - _POLECENIA_Z_ROZGALEZIENIEM_TORU
    assert not poza_lista, (
        "Adaptery okna wybierają tor księgowy poza nazwaną listą — dopisz "
        "je do nagłówka `klienci/polecenia.py` (z numerem i powodem) oraz do "
        f"`_POLECENIA_Z_ROZGALEZIENIEM_TORU`: {sorted(poza_lista)}"
    )

    zniknely = _POLECENIA_Z_ROZGALEZIENIEM_TORU - znalezione
    assert not zniknely, (
        "Lista wymienia adaptery, które już nie rozgałęziają się po torze "
        f"— zaktualizuj nagłówek modułu i tę listę: {sorted(zniknely)}"
    )


# ---------------------------------------------------------------------
# Reguła 17: bazę otwiera wyłącznie `klienci/sesja.otworz_baze`
#
# ---------------------------------------------------------------------


def _wywolania_kwalifikowane(drzewo: ast.Module) -> list[tuple[int, str]]:
    """Wywołania, których cel da się rozwiązać statycznie z importów
    modułu, jako `(linia, "pełny.moduł.funkcja")`.

    Obsługuje `from M import f [as g]` + `g`, `import M as X` +
    `X.f`, `from P import m [as X]` + `X.f` (wtedy cel to `P.m.f`) i
    `import M` + `M.f` dla nazwy jednoczłonowej (`sqlite3`). Cel
    nierozwiązywalny jest pomijany, jak w `_wywolania_mutacji`."""
    return _cele_wywolan(drzewo, _mapa_importow(drzewo))


def _mapa_importow(drzewo: ast.Module) -> dict[str, str]:
    """Nazwa lokalna -> pełna nazwa z importów modułu (patrz
    `_wywolania_kwalifikowane`)."""
    nazwy: dict[str, str] = {}
    for node in ast.walk(drzewo):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                nazwy[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    nazwy[alias.asname] = alias.name
                elif "." not in alias.name:
                    nazwy[alias.name] = alias.name
    return nazwy


def _cele_wywolan(wezel: ast.AST, nazwy: dict[str, str]) -> list[tuple[int, str]]:
    """Rozwiązane cele wywołań w poddrzewie `wezel` (moduł albo funkcja)."""
    wynik: list[tuple[int, str]] = []
    for node in ast.walk(wezel):
        if not isinstance(node, ast.Call):
            continue
        cel = node.func
        if isinstance(cel, ast.Name) and cel.id in nazwy:
            wynik.append((node.lineno, nazwy[cel.id]))
        elif (
            isinstance(cel, ast.Attribute)
            and isinstance(cel.value, ast.Name)
            and cel.value.id in nazwy
        ):
            wynik.append((node.lineno, f"{nazwy[cel.value.id]}.{cel.attr}"))
    return wynik


#: Wywołania, które otwierają albo migrują bazę z pominięciem
#: `klienci.sesja.otworz_baze`.
_OTWARCIA_BAZY = frozenset(
    {"eliczydlo.core.db.polacz", "eliczydlo.core.db.migruj", "sqlite3.connect"}
)

#: Pliki spoza `core/` i `klienci/sesja.py`, którym WOLNO otworzyć bazę
#: samodzielnie — każdy z powodem (wzór `_CLI_BEZ_GALEZI`).
_OTWARCIE_BAZY_POZA_SESJA: dict[str, str] = {
    "uslugi/inicjacja.py": (
        "`podmiot zaloz` ZAKŁADA nową bazę nowego podmiotu, więc ma ją "
        "utworzyć i zmigrować niezależnie od `[baza] migracja_przy_starcie`. "
        "Nie może wołać `klienci.sesja` (domena nie importuje klientów, "
        "reguła 2); straż (`zapewnij_baze_nie_zniknela`) woła sama, "
        "a pusty katalog wymusza `_zapewnij_wolny_katalog`."
    ),
    "klienci/wykonawca_zdalny.py": (
        "Kopia i znacznik świeżości czytają bazę połączeniem `mode=ro` z "
        "`query_only`: `otworz_baze` migruje i zapisuje (WAL, straże), a "
        "odczyt kopii nie może zmienić pliku, który opisuje. Zapisy idą "
        "przez `sesja.otworz_baze`."
    ),
    "konta/magazyn.py": (
        "`web.db` strony (konta, sesje, tokeny operacji, dziennik logowań) "
        "to osobny plik, nie baza księgowa: bez migracji księgi, podmiotu "
        "i straży . Otwiera go wyłącznie `konta.magazyn.otworz`."
    ),
}


def _otwarcia_bazy(sciezka: Path) -> list[str]:
    return [
        f"{sciezka.relative_to(PACKAGE_ROOT).as_posix()}:{linia} -> {cel}"
        for linia, cel in _wywolania_kwalifikowane(_parsuj(sciezka))
        if cel in _OTWARCIA_BAZY
    ]


def test_regula_17_baze_otwiera_wylacznie_sesja_klienta():
    """Reguła 17: `db.polacz`, `db.migruj` i `sqlite3.connect` woła
    wyłącznie `core/**` i `klienci/sesja.py` (plus wyjątki imienne z
    powodem w `_OTWARCIE_BAZY_POZA_SESJA`).

    Powód jest zmierzony: `ksef.pull.pull` otwierał i migrował
    bazę sam, a `__main__` zapisywał ślad środowiska na gołym
    `db.polacz`. Po dniu P timer na serwerze zmigrowałby bazę mimo
    `[baza] migracja_przy_starcie = false`, a laptop z zarchiwizowaną bazą
    założyłby pustą w jej miejscu — bez straży, bez `[tryb]
    przeniesiono_na`, po cichu, bo zadanie w tle nie ma człowieka.

    MUTACJA-DOWOD: przywróć `conn = db.polacz(cfg.sciezka("baza_danych"))`
    na początku `ksef.pull.pull` (z importem `db`) — ten test wskazuje
    `ksef/pull.py`, pozostałe reguły milczą."""
    sesja = KLIENCI_ROOT / "sesja.py"
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(PACKAGE_ROOT):
        if CORE_ROOT in sciezka.parents or sciezka == sesja:
            continue
        if sciezka.relative_to(PACKAGE_ROOT).as_posix() in _OTWARCIE_BAZY_POZA_SESJA:
            continue
        naruszenia.extend(_otwarcia_bazy(sciezka))

    assert not naruszenia, (
        "Baza otwierana z pominięciem `klienci.sesja.otworz_baze` (straże "
        ", `[tryb] przeniesiono_na`, klucz migracji):\n  "
        + "\n  ".join(naruszenia)
        + "\nOtwórz bazę w powłoce przez `otworz_baze` i podaj `conn` dalej."
    )


def test_regula_17_wyjatki_naprawde_otwieraja_baze():
    """Druga strona listy imiennej: wyjątek, którego plik już bazy nie
    otwiera, jest martwym pozwoleniem i ma zniknąć."""
    martwe = []
    for wzgledna in _OTWARCIE_BAZY_POZA_SESJA:
        sciezka = PACKAGE_ROOT / wzgledna
        assert sciezka.is_file(), f"wyjątek wskazuje nieistniejący plik: {wzgledna}"
        if not _otwarcia_bazy(sciezka):
            martwe.append(wzgledna)
    assert not martwe, f"Martwe wyjątki w `_OTWARCIE_BAZY_POZA_SESJA`: {martwe}"


def test_regula_17_widzi_otwarcie_w_sesji():
    """Reguła nie jest ślepa: `klienci/sesja.py` (wyłączony z reguły)
    naprawdę zawiera `db.polacz` i `db.migruj`, które rozwiązywacz
    importów rozpoznaje."""
    cele = {cel for _, cel in _wywolania_kwalifikowane(_parsuj(KLIENCI_ROOT / "sesja.py"))}
    assert {"eliczydlo.core.db.polacz", "eliczydlo.core.db.migruj"} <= cele


# ---------------------------------------------------------------------
# Reguły 11–16: strona (`web/**`), proces kolejki (`worker/**`) i
# szablony
#
# Katalogi `web/` i `worker/` jeszcze nie istnieją. Każda
# reguła jest funkcją `_naruszenia_NN(korzen)` liczoną od korzenia
# pakietu, więc:
# - test na prawdziwym drzewie woła ją z `PACKAGE_ROOT` — dziś zbiór
#   plików jest pusty i pętla kończy się sukcesem, nie pominięciem;
#   gdy katalogi powstaną, te same testy zaczną je sprawdzać;
# - dowód mutacyjny (`test_reguly_11_16_mutacja_czerwieni_dokladnie_
#   jedna`) buduje drzewo `eliczydlo/` pod `tmp_path` z jednym plikiem
#   łamiącym jedną regułę i sprawdza, że czerwieni się DOKŁADNIE ta
#   jedna reguła z sześciu.
# ---------------------------------------------------------------------


def _pliki_web_worker(korzen: Path) -> list[Path]:
    return [
        *_wszystkie_pliki_py(korzen / "web"),
        *_wszystkie_pliki_py(korzen / "worker"),
    ]


def _importuje(modul: str, zakazany: str) -> bool:
    return modul == zakazany or modul.startswith(f"{zakazany}.")


def _pod_type_checking(warunek: ast.expr) -> bool:
    return (isinstance(warunek, ast.Name) and warunek.id == "TYPE_CHECKING") or (
        isinstance(warunek, ast.Attribute) and warunek.attr == "TYPE_CHECKING"
    )


def _drzewo_runtime(drzewo: ast.Module) -> ast.Module:
    """Kopia modułu bez gałęzi `if TYPE_CHECKING:` — importy tylko dla
    adnotacji nie istnieją w czasie działania (`worker/petla.py` bierze
    tak `sqlite3.Connection` do sygnatur)."""

    class _Bez(ast.NodeTransformer):
        def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
            if _pod_type_checking(node.test):
                return node.orelse
            self.generic_visit(node)
            return node

    kopia = _Bez().visit(ast.parse(ast.unparse(drzewo)))
    assert isinstance(kopia, ast.Module)
    return kopia


def _naruszenia_11(korzen: Path) -> list[str]:
    """`web/**` i `worker/**` nie importują w czasie działania PySide6,
    `eliczydlo.gui` ani `sqlite3` — bez wyjątków: bazę księgową otwiera
    `klienci.sesja`, a `web.db` obsługuje `konta/`. Importy pod `if
    TYPE_CHECKING:` (same adnotacje) reguła pomija."""
    naruszenia = []
    for sciezka in _pliki_web_worker(korzen):
        for modul in sorted(_importowane_moduly(_drzewo_runtime(_parsuj(sciezka)))):
            if any(_importuje(modul, z) for z in ("PySide6", "eliczydlo.gui", "sqlite3")):
                naruszenia.append(f"{sciezka.relative_to(korzen).as_posix()} -> {modul}")
    return naruszenia


#: Typy, których strona i worker NIE budują same (dane faktury
#: buduje jedno miejsce, nie trzecia kopia w `web/`).
_KONSTRUKCJE_ZAKAZANE_W_WEB = frozenset({"DaneFaktury", "PozycjaFaktury"})


def _naruszenia_12(korzen: Path) -> list[str]:
    """Lustro reguły 3 dla `web/**` i `worker/**`: bez `decimal`, bez
    `eliczydlo.podatki.stawki_*` i bez konstruowania `DaneFaktury` /
    `PozycjaFaktury` — strona podaje i odbiera napisy, nie liczy."""
    naruszenia = []
    for sciezka in _pliki_web_worker(korzen):
        drzewo = _parsuj(sciezka)
        wzgledna = sciezka.relative_to(korzen).as_posix()
        for modul in sorted(_importowane_moduly(drzewo)):
            if _importuje(modul, "decimal") or modul.startswith("eliczydlo.podatki.stawki_"):
                naruszenia.append(f"{wzgledna} -> {modul}")
        for node in ast.walk(drzewo):
            if not isinstance(node, ast.Call):
                continue
            cel = node.func
            nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
            if nazwa in _KONSTRUKCJE_ZAKAZANE_W_WEB:
                naruszenia.append(f"{wzgledna}:{node.lineno} buduje {nazwa}(...)")
    return naruszenia


def _naruszenia_13(korzen: Path) -> list[str]:
    """Lustro reguły 10: strona i worker nie rozstrzygają toru
    porównaniem `rodzaj_ksiegi` — pytają `prowadzi_ksiegi_handlowe(cfg)`
    (a najlepiej wcale, bo tor wybiera adapter). Bez wyjątków."""
    return [
        f"{sciezka.relative_to(korzen).as_posix()}:{linia}"
        for sciezka in _pliki_web_worker(korzen)
        for linia in _porownania_rodzaju_ksiegi(_parsuj(sciezka))
    ]


#: Trasy POST, które NIE wołają adaptera ani kolejki — każda z powodem
#: (wzór `_CLI_BEZ_GALEZI`). Klucz: `"web/plik.py:/sciezka"`.
#:
#: c: wyłącznie uwierzytelnianie strony. Nie dotykają bazy
#: księgowej ani domeny — piszą tylko do `web.db` przez `konta.magazyn`
#: (konto, sesja, drugi składnik, dziennik logowań), więc nie mają czego
#: wołać z `klienci.polecenia` ani z kolejki. Odpowiednikiem w wierszu
#: poleceń są `eliczydlo web konto-*` (te same funkcje `web.auth.konto`).
_POWOD_LOGOWANIE = (
    "uwierzytelnianie strony: zapis tylko do web.db "
    "przez konta.magazyn, bez bazy księgowej i bez domeny"
)
_WEB_POST_BEZ_POLECENIA: dict[str, str] = {
    "web/trasy/logowanie.py:/logowanie": f"hasło — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/logowanie/drugi-skladnik": f"kod TOTP albo zapasowy — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/logowanie/passkey/opcje": f"wyzwanie passkey do sesji — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/logowanie/passkey": f"weryfikacja passkey — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/logowanie/link/{token}": (
        f"jednorazowy link rejestracji z `web konto-zaloz` — {_POWOD_LOGOWANIE}"
    ),
    "web/trasy/logowanie.py:/logowanie/rejestracja/totp": f"rejestracja TOTP — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/logowanie/rejestracja/passkey/opcje": (
        f"opcje rejestracji passkey — {_POWOD_LOGOWANIE}"
    ),
    "web/trasy/logowanie.py:/logowanie/rejestracja/passkey": f"rejestracja passkey — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/logowanie/rejestracja/koniec": f"koniec sesji rejestracji — {_POWOD_LOGOWANIE}",
    "web/trasy/logowanie.py:/wyloguj": f"wylogowanie (usunięcie sesji) — {_POWOD_LOGOWANIE}",
    # podtrzymanie sesji przy pisaniu: trasa nic nie zapisuje, straż sesji odnotowuje aktywność tego żądania
    "web/trasy/sesja.py:/sesja/aktywna": "podtrzymanie sesji przy pisaniu, bez zapisu (straż sesji odnotowuje aktywność)",
    # podgląd spisu z natury przed zapisem remanentu (nieodwracalnego). Składa spis TĄ SAMĄ funkcją co okno
    # (`klienci.formularze_remanentu.zbierz_spis`) i niczego nie zapisuje; zapis idzie przez `/remanenty/zapisz`,
    # która woła `polecenia.zapisz_remanent_*`.
    "web/trasy/remanenty.py:/remanenty/podglad": (
        "podgląd spisu z natury (krok 1 wpisu remanentu): `formularze_remanentu.zbierz_spis`, bez zapisu i bez bazy"
    ),
    # podgląd spisu z natury przed zapisem (wartość i VAT z `uslugi.zakonczenie.sumy_spisu`); zapis idzie przez
    # istniejące trasy spisu, które potwierdzają frazą.
    "web/trasy/remanenty.py:/remanenty/zakonczenie/spis/podglad": (
        "podgląd spisu z natury na dzień zakończenia: sumy usługi, bez zapisu i bez bazy"
    ),
    "web/trasy/remanenty.py:/remanenty/przeksztalcenie/spis/podglad": (
        "podgląd spisu z natury na dzień wpisu przekształcenia: sumy usługi, bez zapisu i bez bazy"
    ),
}


def _trasy_post(drzewo: ast.Module) -> list[tuple[str, ast.AST]]:
    """`(ścieżka, funkcja)` dla funkcji z dekoratorem `@<cokolwiek>.post`
    (FastAPI: `@app.post`, `@router.post`)."""
    trasy = []
    for node in ast.walk(drzewo):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dekorator in node.decorator_list:
            if (
                isinstance(dekorator, ast.Call)
                and isinstance(dekorator.func, ast.Attribute)
                and dekorator.func.attr == "post"
            ):
                sciezka = ""
                if dekorator.args and isinstance(dekorator.args[0], ast.Constant):
                    sciezka = str(dekorator.args[0].value)
                trasy.append((sciezka, node))
    return trasy


_KOLEJKA_ZLEC = "eliczydlo.uslugi.kolejka.zlec"


def _cele_z_domknieciem(
    funkcja: ast.AST, mapa: dict[str, str], lokalne: dict[str, ast.AST]
) -> set[str]:
    """Cele wywołań trasy oraz funkcji tego samego modułu, które trasa woła, przechodnio.
    Trasa, która chowa zapis w prywatnej funkcji z tego samego pliku, nie omija przez to reguły."""
    cele: set[str] = set()
    odwiedzone = {getattr(funkcja, "name", "")}
    do_zbadania: list[ast.AST] = [funkcja]
    while do_zbadania:
        wezel = do_zbadania.pop()
        cele.update(cel for _, cel in _cele_wywolan(wezel, mapa))
        for node in ast.walk(wezel):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in lokalne
                and node.func.id not in odwiedzone
            ):
                odwiedzone.add(node.func.id)
                do_zbadania.append(lokalne[node.func.id])
    return cele


def _naruszenia_14(korzen: Path) -> list[str]:
    """Każda trasa POST w `web/**` woła funkcję z `klienci/polecenia.py`
    albo `uslugi.kolejka.zlec` — strona niczego nie wykonuje sama, a
    operacje sieciowe idą przez kolejkę do workera.

    Dodatkowo trasa POST (także przez funkcję pomocniczą z tego samego pliku) nie woła
    wprost żadnej funkcji mutującej z `uslugi/` ani z domeny. Odczyty z `uslugi/` są dozwolone:
    nie zmieniają stanu. Zapis musi przejść przez adapter (`klienci/polecenia.py`).
    Zbiór mutacji bierze się z `_funkcje_mutujace_szeroko(True)`, tego samego detektora co
    reguła 1, tyle że z `uslugi/`."""
    mutujace = _funkcje_mutujace_szeroko(True)
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(korzen / "web"):
        drzewo = _parsuj(sciezka)
        mapa = _mapa_importow(drzewo)
        lokalne = {
            w.name: w for w in drzewo.body if isinstance(w, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        wzgledna = sciezka.relative_to(korzen).as_posix()
        for trasa, funkcja in _trasy_post(drzewo):
            if f"{wzgledna}:{trasa}" in _WEB_POST_BEZ_POLECENIA:
                continue
            cele = _cele_z_domknieciem(funkcja, mapa, lokalne)
            adapter = any(
                cel.startswith("eliczydlo.klienci.polecenia.") or cel == _KOLEJKA_ZLEC for cel in cele
            )
            wprost = sorted(
                cel
                for cel in cele
                if cel != _KOLEJKA_ZLEC and tuple(cel.rpartition(".")[::2]) in mutujace
            )
            if not adapter or wprost:
                opis = "" if adapter else " bez wywołania adaptera"
                if wprost:
                    opis += f" woła wprost mutator {wprost}"
                naruszenia.append(f"{wzgledna}: POST {trasa!r} ({funkcja.name}){opis}")
    return naruszenia


def _naruszenia_15(korzen: Path) -> list[str]:
    """Każde `write_text` w pakiecie ma jawne `newline=`: bez niego
    ten sam plik ma CRLF na Windows i LF na Linuksie, a porównanie bajtów
    laptop/serwer pada na samych końcach linii."""
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(korzen):
        for node in ast.walk(_parsuj(sciezka)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "write_text"
                and not any(k.arg == "newline" for k in node.keywords)
            ):
                naruszenia.append(f"{sciezka.relative_to(korzen).as_posix()}:{node.lineno}")
    return naruszenia


#: Filtry Jinja, które LICZĄ (reguła 16). Kwoty przychodzą z adaptera
#: jako gotowe napisy (`core.kwoty.formatuj_kwote`).
_FILTRY_LICZACE = frozenset({"sum", "round", "int", "float", "abs"})


def _jinja2():
    """Reguła 16 WYMAGA jinja2: pominięta reguła architektury nie pilnuje
    niczego, więc brak biblioteki czerwieni test z instrukcją."""
    try:
        import jinja2
        from jinja2 import nodes
    except ImportError:
        pytest.fail(
            "Reguła 16 (szablony strony) wymaga jinja2, a venv go nie ma. "
            'Zainstaluj extras web: pip install -e "src[web,dev]" '
            '(na laptopie z oknem: "src[gui,web,dev]").'
        )
    return jinja2, nodes


def _naruszenia_16(korzen: Path) -> list[str]:
    """Szablony `web/szablony/**` nie liczą: bez operatorów `+ - * / //
    % **` i bez filtrów `sum`, `round`, `int`, `float`, `abs`. Szablon
    parsowany przez `jinja2.Environment.parse`, więc łapie wyrażenia,
    a nie napisy wyglądające jak działania w treści strony."""
    jinja2, nodes = _jinja2()
    operatory = (nodes.Add, nodes.Sub, nodes.Mul, nodes.Div, nodes.FloorDiv, nodes.Mod, nodes.Pow)
    katalog = korzen / "web" / "szablony"
    pliki = sorted(p for p in katalog.rglob("*") if p.is_file()) if katalog.is_dir() else []
    srodowisko = jinja2.Environment()
    naruszenia = []
    for sciezka in pliki:
        wzgledna = sciezka.relative_to(korzen).as_posix()
        try:
            drzewo = srodowisko.parse(sciezka.read_text(encoding="utf-8"))
        except jinja2.TemplateSyntaxError as blad:
            # Szablon, którego jinja2 nie parsuje, nie ma drzewa do sprawdzenia: nazwa pliku idzie do asercji.
            naruszenia.append(f"{wzgledna}:{blad.lineno} błąd składni: {blad.message}")
            continue
        for wezel in drzewo.find_all(operatory):
            naruszenia.append(f"{wzgledna}:{wezel.lineno} {type(wezel).__name__}")
        for wezel in drzewo.find_all(nodes.Filter):
            if wezel.name in _FILTRY_LICZACE:
                naruszenia.append(f"{wzgledna}:{wezel.lineno} |{wezel.name}")
    return naruszenia


_REGULY_WEB: dict[int, Callable[[Path], list[str]]] = {
    11: _naruszenia_11,
    12: _naruszenia_12,
    13: _naruszenia_13,
    14: _naruszenia_14,
    15: _naruszenia_15,
    16: _naruszenia_16,
}


def test_regula_11_web_i_worker_bez_qt_gui_i_sqlite3():
    """MUTACJA-DOWOD: `import sqlite3` w `web/<plik>.py` — patrz
    `test_reguly_11_16_mutacja_czerwieni_dokladnie_jedna[11]`."""
    naruszenia = _naruszenia_11(PACKAGE_ROOT)
    assert not naruszenia, f"web/worker importują PySide6, gui albo sqlite3: {naruszenia}"


def test_regula_12_web_i_worker_nie_licza():
    """MUTACJA-DOWOD: `from decimal import Decimal` w `worker/<plik>.py` —
    przypadek [12] testu mutacyjnego."""
    naruszenia = _naruszenia_12(PACKAGE_ROOT)
    assert not naruszenia, f"web/worker liczą albo budują dane faktury: {naruszenia}"


def test_regula_13_web_i_worker_bez_porownan_rodzaju_ksiegi():
    """MUTACJA-DOWOD: `cfg.rodzaj_ksiegi == "ksiegi_handlowe"` w
    `web/<plik>.py` — przypadek [13] testu mutacyjnego."""
    naruszenia = _naruszenia_13(PACKAGE_ROOT)
    assert not naruszenia, (
        "web/worker rozstrzygają tor porównaniem `rodzaj_ksiegi`:\n  "
        + "\n  ".join(naruszenia)
    )


def test_regula_14_trasy_post_wolaja_adapter_albo_kolejke():
    """MUTACJA-DOWOD: trasa `@router.post` bez wywołania z
    `klienci.polecenia` ani `uslugi.kolejka.zlec` — przypadek [14]."""
    naruszenia = _naruszenia_14(PACKAGE_ROOT)
    assert not naruszenia, (
        "Trasy POST, które nie wołają `klienci.polecenia` ani "
        "`uslugi.kolejka.zlec` (wyjątki: `_WEB_POST_BEZ_POLECENIA`):\n  "
        + "\n  ".join(naruszenia)
    )


def test_regula_14_wyjatki_wskazuja_istniejace_trasy():
    martwe = []
    for klucz in _WEB_POST_BEZ_POLECENIA:
        wzgledna, _, trasa = klucz.partition(":")
        sciezka = PACKAGE_ROOT / wzgledna
        if not sciezka.is_file() or trasa not in {t for t, _ in _trasy_post(_parsuj(sciezka))}:
            martwe.append(klucz)
    assert not martwe, f"Martwe wyjątki w `_WEB_POST_BEZ_POLECENIA`: {martwe}"


def test_regula_15_write_text_ma_jawny_newline():
    """MUTACJA-DOWOD: usuń `newline="\\n"` z `zapisz_wydruk_skladki` w
    `uslugi/podatki.py` — ten test wskazuje plik i linię (oraz przypadek
    `_skladka` w `test_wydruki_bez_cr.py`, który mierzy bajty)."""
    naruszenia = _naruszenia_15(PACKAGE_ROOT)
    assert not naruszenia, (
        "`write_text` bez jawnego `newline=` (CRLF na Windows, LF na "
        "serwerze):\n  " + "\n  ".join(naruszenia)
    )


def test_regula_16_szablony_nie_licza():
    """MUTACJA-DOWOD: `{{ kwota * 2 }}` albo `{{ pozycje|sum }}` w
    szablonie — przypadki [16] i [16-filtr] testu mutacyjnego."""
    naruszenia = _naruszenia_16(PACKAGE_ROOT)
    assert not naruszenia, f"Szablony strony liczą: {naruszenia}"


#: Jeden plik łamiący jedną regułę; klucz `regula` albo `regula-wariant`.
_MUTACJE_WEB: dict[str, tuple[str, str]] = {
    "11": ("web/trasy.py", "import sqlite3\n"),
    "11-gui": ("worker/petla.py", "from eliczydlo.gui import polecenia\n"),
    "11-else": (
        "worker/petla.py",
        "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    pass\n"
        "else:\n    import sqlite3\n",
    ),
    "12": ("worker/petla.py", "from decimal import Decimal\n"),
    "12-faktura": (
        "web/faktury.py",
        "from eliczydlo.faktury.model import DaneFaktury\n\n\n"
        "def zbuduj():\n    return DaneFaktury()\n",
    ),
    "13": ("web/tor.py", "def tor(cfg):\n    return cfg.rodzaj_ksiegi == 'ksiegi_handlowe'\n"),
    "14-uslugi": (
        "web/trasy.py",
        "from fastapi import APIRouter\nfrom eliczydlo.klienci import polecenia\n"
        "from eliczydlo.uslugi import backup as uslugi_backup\n\nrouter = APIRouter()\n\n\n"
        "@router.post('/kopia')\ndef kopia(cfg, conn, kontekst):\n"
        "    polecenia.stan_kopii(cfg, conn)\n"
        "    return uslugi_backup.zrob_kopie(cfg, conn, kontekst=kontekst)\n",
    ),
    "14-domkniecie": (
        "web/trasy.py",
        "from fastapi import APIRouter\nfrom eliczydlo.klienci import polecenia\n"
        "from eliczydlo.uslugi import backup as uslugi_backup\n\nrouter = APIRouter()\n\n\n"
        "def _zapisz(cfg, conn, kontekst):\n"
        "    return uslugi_backup.zrob_kopie(cfg, conn, kontekst=kontekst)\n\n\n"
        "@router.post('/kopia')\ndef kopia(cfg, conn, kontekst):\n"
        "    polecenia.stan_kopii(cfg, conn)\n"
        "    return _zapisz(cfg, conn, kontekst)\n",
    ),
    "14": (
        "web/trasy.py",
        "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n\n"
        "@router.post('/faktury')\ndef wystaw(dane):\n    return dane\n",
    ),
    "15": ("worker/zapis.py", "def zapisz(p, t):\n    p.write_text(t, encoding='utf-8')\n"),
    "16": ("web/szablony/pulpit.html", "<p>{{ kwota * 2 }}</p>\n"),
    "16-filtr": ("web/szablony/lista.html", "<p>{{ pozycje|sum }}</p>\n"),
}


def _drzewo_tymczasowe(tmp_path: Path, pliki: dict[str, str]) -> Path:
    korzen = tmp_path / "eliczydlo"
    for wzgledna, tresc in pliki.items():
        sciezka = korzen / wzgledna
        sciezka.parent.mkdir(parents=True, exist_ok=True)
        sciezka.write_bytes(tresc.encode("utf-8"))
    return korzen


@pytest.mark.parametrize("przypadek", sorted(_MUTACJE_WEB))
def test_reguly_11_16_mutacja_czerwieni_dokladnie_jedna(tmp_path, przypadek):
    """MUTACJA-DOWOD reguł 11–16 na plikach tymczasowych: jeden plik
    łamiący jedną regułę czerwieni DOKŁADNIE tę regułę z sześciu."""
    plik, tresc = _MUTACJE_WEB[przypadek]
    korzen = _drzewo_tymczasowe(tmp_path, {plik: tresc})
    czerwone = {nr for nr, regula in _REGULY_WEB.items() if regula(korzen)}
    assert czerwone == {int(przypadek.split("-")[0])}, (przypadek, czerwone)


def test_reguly_11_16_przepuszczaja_poprawna_strone(tmp_path):
    """Druga strona dowodu: poprawna trasa (adapter z `klienci.polecenia`,
    zlecenie przez `uslugi.kolejka.zlec`), worker i szablon z gotowymi
    napisami nie czerwienią żadnej reguły — reguły nie są nadgorliwe."""
    korzen = _drzewo_tymczasowe(
        tmp_path,
        {
            "web/trasy.py": (
                "from fastapi import APIRouter\n\n"
                "from eliczydlo.klienci import polecenia\n"
                "from eliczydlo.uslugi import kolejka\n\n"
                "router = APIRouter()\n\n\n"
                "@router.post('/remanenty/eksport')\n"
                "def eksport(cfg, conn, kontekst):\n"
                "    return polecenia.eksportuj_remanenty(cfg, conn, kontekst=kontekst)\n\n\n"
                "@router.post('/ksef/pobierz')\n"
                "def pobierz(conn, token):\n"
                "    return kolejka.zlec(conn, token, 'ksef_pull', {})\n"
            ),
            "worker/zapis.py": (
                "from typing import TYPE_CHECKING\n\n"
                "if TYPE_CHECKING:\n    import sqlite3\n\n\n"
                "def zapisz(p, t):\n    p.write_text(t, encoding='utf-8', newline='\\n')\n"
            ),
            "web/szablony/pulpit.html": (
                "{% for w in wiersze %}<td>{{ w.kwota }}</td>{% endfor %}"
                "<p>{{ podsumowanie ~ ' zł' }}</p>\n"
            ),
        },
    )
    assert {nr: regula(korzen) for nr, regula in _REGULY_WEB.items()} == {
        nr: [] for nr in _REGULY_WEB
    }


# ---------------------------------------------------------------------
# Reguła 18: proxy wyjścia jest
# samodzielny — wyłącznie biblioteka standardowa i własny pakiet
# ---------------------------------------------------------------------


def _naruszenia_18(korzen: Path) -> list[str]:
    """Pliki `proxy/**` importujące cokolwiek spoza biblioteki standardowej
    i `eliczydlo.proxy`. Proxy działa jako osobny użytkownik bez dostępu do
    `/var/lib/eliczydlo` (unit `eliczydlo-proxy.service`): import configu,
    bazy albo biblioteki z venv dawałby mu kod, którego jego piaskownica nie
    przewiduje, a granica „proxy nic nie wie o księgach” przestałaby być
    sprawdzalna."""
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(korzen / "proxy"):
        for modul in sorted(_importowane_moduly(_parsuj(sciezka))):
            if _importuje(modul, "eliczydlo.proxy"):
                continue
            if modul == "eliczydlo.bledy" or modul.startswith("eliczydlo.bledy."):
                # liść bez zależności (tylko `typing`): odmowy proxy
                # (`konfiguracja.start_proxy`) też idą przez jedną klasę
                continue
            if modul.split(".")[0] in sys.stdlib_module_names or modul == "__future__":
                continue
            naruszenia.append(f"{sciezka.relative_to(korzen).as_posix()} -> {modul}")
    return naruszenia


def test_regula_18_proxy_tylko_biblioteka_standardowa():
    """MUTACJA-DOWOD: `from eliczydlo.core import config` albo `import
    httpx` w `proxy/serwer.py` — patrz
    `test_regula_18_mutacja_czerwieni`."""
    naruszenia = _naruszenia_18(PACKAGE_ROOT)
    assert not naruszenia, f"proxy importuje spoza stdlib i własnego pakietu: {naruszenia}"


@pytest.mark.parametrize(
    "tresc",
    ["from eliczydlo.core import config\n", "import httpx\n", "import eliczydlo.klienci.sesja\n"],
)
def test_regula_18_mutacja_czerwieni(tmp_path, tresc):
    korzen = _drzewo_tymczasowe(tmp_path, {"proxy/serwer.py": tresc})
    naruszenia = _naruszenia_18(korzen)
    assert f"proxy/serwer.py -> {tresc.split()[1]}" in naruszenia, naruszenia


def test_regula_18_przepuszcza_stdlib_i_wlasny_pakiet(tmp_path):
    korzen = _drzewo_tymczasowe(
        tmp_path,
        {
            "proxy/__main__.py": (
                "from __future__ import annotations\n\nimport asyncio\nimport os.path\n"
                "from eliczydlo.proxy.serwer import Proxy\n"
            )
        },
    )
    assert _naruszenia_18(korzen) == []


# ---------------------------------------------------------------------
# Reguła 19: dane faktury z napisów formularza buduje JEDNO miejsce
# (`klienci/formularze_faktury.py`)
# ---------------------------------------------------------------------

#: Konstruktory, których poza `faktury/**` i wspólną funkcją nie woła nikt:
#: przed krokiem 2.0 `gui/kreator_faktury.py` i `__main__.py` miały po
#: własnej kopii z różnicami (przycinanie, pola wymagane, odczyt liczb), a
#: strona dołożyłaby trzecią. Reguła 12 pilnuje tego samego dla `web/**` i
#: `worker/**` po NAZWIE konstruktora; ta rozwiązuje cel przez importy
#: (`import ... as`, `from ... import X as Y`, `model.X`), więc alias jej
#: nie obchodzi, i obejmuje cały pakiet, w tym `gui/**` i `__main__`.
_KONSTRUKTORY_DANYCH_FAKTURY = frozenset(
    f"eliczydlo.faktury.model.{nazwa}" for nazwa in ("DaneFaktury", "PozycjaFaktury", "Podmiot")
)
_BUDOWNICZY_DANYCH_FAKTURY = "klienci/formularze_faktury.py"


def _naruszenia_19(korzen: Path) -> list[str]:
    naruszenia = []
    for sciezka in _wszystkie_pliki_py(korzen):
        wzgledna = sciezka.relative_to(korzen).as_posix()
        if wzgledna == _BUDOWNICZY_DANYCH_FAKTURY or wzgledna.startswith("faktury/"):
            continue
        naruszenia.extend(
            f"{wzgledna}:{linia} buduje {cel.rsplit('.', 1)[1]}(...)"
            for linia, cel in _wywolania_kwalifikowane(_parsuj(sciezka))
            if cel in _KONSTRUKTORY_DANYCH_FAKTURY
        )
    return naruszenia


def test_regula_19_dane_faktury_buduje_tylko_wspolna_funkcja():
    """Reguła 19: `DaneFaktury`, `PozycjaFaktury` i `Podmiot` (z
    `faktury.model`) konstruuje wyłącznie `faktury/**` (model, odtworzenie
    z bazy) i `klienci/formularze_faktury.py`. Okno, wiersz poleceń i
    strona podają napisy do tej funkcji i dostają gotowe dane albo odmowę.

    MUTACJA-DOWOD: `DaneFaktury` (też pod aliasem importu) w
    `web/<plik>.py`, `gui/<plik>.py` albo `__main__.py` —
    `test_regula_19_mutacja_czerwieni`. Wykonana ręcznie na
    `gui/kreator_faktury.py` (przywrócony konstruktor `PozycjaFaktury(`):
    czerwony ten test, reguła 12 milczy (to nie `web/`), po cofnięciu
    zielony."""
    naruszenia = _naruszenia_19(PACKAGE_ROOT)
    assert not naruszenia, (
        "Dane faktury budowane poza `klienci/formularze_faktury.py` "
        "naruszenia:\n  " + "\n  ".join(naruszenia)
    )


@pytest.mark.parametrize(
    ("plik", "tresc"),
    [
        (
            "web/faktury.py",
            "from eliczydlo.faktury.model import DaneFaktury\n\n\n"
            "def zbuduj():\n    return DaneFaktury()\n",
        ),
        (
            "gui/kreator.py",
            "from eliczydlo.faktury.model import PozycjaFaktury as P\n\n\n"
            "def zbierz():\n    return P()\n",
        ),
        (
            "__main__.py",
            "from eliczydlo.faktury import model\n\n\ndef zbuduj():\n    return model.Podmiot()\n",
        ),
    ],
)
def test_regula_19_mutacja_czerwieni(tmp_path, plik, tresc):
    korzen = _drzewo_tymczasowe(tmp_path, {plik: tresc})
    assert len(_naruszenia_19(korzen)) == 1, _naruszenia_19(korzen)


def test_regula_19_przepuszcza_wspolna_funkcje_i_odtworzenie(tmp_path):
    """Druga strona dowodu: wspólny budowniczy i `faktury/**` mogą
    konstruować, a samo użycie typu w adnotacji nie jest konstrukcją."""
    konstrukcja = (
        "from eliczydlo.faktury.model import DaneFaktury\n\n\n"
        "def zbuduj():\n    return DaneFaktury()\n"
    )
    korzen = _drzewo_tymczasowe(
        tmp_path,
        {
            "klienci/formularze_faktury.py": konstrukcja,
            "faktury/odtworz.py": konstrukcja,
            "gui/ekran.py": (
                "from eliczydlo.faktury.model import DaneFaktury\n\n\n"
                "def przyjmij(dane: DaneFaktury) -> DaneFaktury:\n    return dane\n"
            ),
        },
    )
    assert _naruszenia_19(korzen) == []


# ---------------------------------------------------------------------
# Reguła 8, ciąg dalszy: lista
# imienna dla `uslugi.pit37`
#
# Informacje od płatników i zestawienie PIT-37 opisują dochody OSOBY
# FIZYCZNEJ — spółka ich nie ma, więc wszystkie cztery funkcje stoją
# pod bramą `wymagaj_kpir`. Lista bez bramy jest pusta i to też jest
# zapis decyzji: nowa funkcja w module musi trafić na jedną z list.
# Moduł importowany w funkcji, nie w nagłówku pliku — sekcja jest
# dopiskiem na końcu.
# ---------------------------------------------------------------------


def _uslugi_pit37():
    from eliczydlo.uslugi import pit37

    return pit37


_R8_PIT37_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    "zapisz_informacje": lambda cfg, conn: _uslugi_pit37().zapisz_informacje(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 PIT-37"),
        rok=2027,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca",
        platnik_nip=NIP_TESTOWY,
        zrodlo="stosunek_pracy",
        przychod_tekst="1000,00",
        koszty_tekst="250,00",
        dochod_tekst="750,00",
        zaliczka_tekst="90,00",
        skladki_tekst="137,10",
    ),
    "usun_informacje": lambda cfg, conn: _uslugi_pit37().usun_informacje(
        cfg, conn, 1, kontekst=kontekst_testowy("reguła 8 PIT-37")
    ),
    "lista_informacji": lambda cfg, conn: _uslugi_pit37().lista_informacji(cfg, conn),
    "zestawienie": lambda cfg, conn: _uslugi_pit37().zestawienie(cfg, conn, 2027),
}

_R8_PIT37_BEZ_BRAMY: dict[str, str] = {}


@pytest.mark.parametrize("nazwa", sorted(_R8_PIT37_POD_BRAMA))
def test_regula_8_pit37_pod_brama_odmawia_spolce(nazwa, spolka_r8):
    cfg, conn = spolka_r8
    przed = _stan_bazy(conn)

    with pytest.raises(KonfiguracjaError):
        _R8_PIT37_POD_BRAMA[nazwa](cfg, conn)

    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła, ale ZMIENIŁA stan bazy — brama musi paść "
        "PRZED jakimkolwiek zapisem."
    )


def test_regula_8_pit37_listy_wyczerpuja_publiczne_funkcje():
    modul = _uslugi_pit37()
    publiczne = _publiczne(modul)
    opisane = set(_R8_PIT37_POD_BRAMA) | set(_R8_PIT37_BEZ_BRAMY)

    assert publiczne == opisane, (
        f"Rozjazd list reguły 8 z modułem `{modul.__name__}`:\n"
        f"  bez przypisania (dopisz do jednej z list, z powodem): "
        f"{sorted(publiczne - opisane)}\n"
        f"  na liście, a nie ma ich w module (wykreśl): {sorted(opisane - publiczne)}"
    )


# ---------------------------------------------------------------------
# Reguła 20: klasa wyjątku w pakiecie ma jedno
# z trzech miejsc: listę dziedzin w `eliczydlo/bledy.py`, listę klas
# poza taksonomią albo łapacz w produkcji. Nazwa z listy dziedzin poza
# `bledy.py` to naruszenie zawsze: łapacz liczy się po nazwie, więc nie
# odróżni drugiej klasy o tej samej nazwie.
#
# Porządek klas błędów: baza `BladProgramuError`, 23 klasy dziedzin
# i 5 klas z polami żyją wyłącznie w `bledy.py`; klasy protokołu okna
# zdalnego (`OdmowaWykonawcyError`, `OdmowaSerweraError`,
# `OdmowaZdalnaError`, `_Zerwanie`) i sygnały strony oraz proxy
# (`WymaganeLogowanie`, `_TrescZaDuza`, `Odmowa`) zostają osobne, bo ich
# `kod` to kod protokołu, nie powód odmowy programu. Analiza jest
# STATYCZNA (AST, bez importu produkcji) — jak w regułach 1-7.
# ---------------------------------------------------------------------


#: Klasy dziedzin (jedna na dziedzinę) z `eliczydlo/bledy.py`.
_DZIEDZINY = frozenset(
    {
        "NieprawidloweDaneError",
        "KonfiguracjaError",
        "BazaError",
        "BackupError",
        "SekretyError",
        "KpirError",
        "KsiegiError",
        "RozliczenieError",
        "FakturyError",
        "KsefError",
        "VatJpkError",
        "VatUeError",
        "OssError",
        "DeklaracjeError",
        "PodatkiError",
        "BankError",
        "KolejkaError",
        "DokumentyError",
        "OknoError",
        "KodekZdalnyError",
        "KontoError",
        "UstawieniaError",
        "InicjacjaError",
        "RejestrError",
        "PrzeniesienieError",
    }
)

#: Podklasy dziedzin z polami czytanymi w produkcji.
_Z_POLAMI = frozenset(
    {
        "FakturaOdrzuconaError",
        "OdpytywanieUPOError",
        "DuplikatDokumentuError",
        "BladFormularzaFakturyError",
        "WynikNierozstrzygniety",
    }
)

#: Klasy poza taksonomią: protokół okna zdalnego i sygnały sterujące.
_POZA = frozenset(
    {
        "OdmowaWykonawcyError",
        "OdmowaSerweraError",
        "OdmowaZdalnaError",
        "_Zerwanie",
        "WymaganeLogowanie",
        "_TrescZaDuza",
        "Odmowa",
        # Podklasa `VatJpkError` z kodem dziedziny. Drugi korzeń `ValueError` trzyma działanie miejsc, które łapią odczyt
        # XML zakupu przez `except ValueError`, więc łapacza po nazwie nie ma i nie jest potrzebny.
        "ZakupXmlError",
    }
)

#: Builtin korzeni dziedziczenia, po których poznaje się klasę wyjątku.
_KORZENIE_WYJATKOW = frozenset(
    {
        "BaseException",
        "Exception",
        "RuntimeError",
        "ValueError",
        "KeyError",
        "TypeError",
        "OSError",
        "LookupError",
        "ArithmeticError",
        "StopIteration",
        "TimeoutError",
    }
)


def _ostatni_czlon(baza: ast.expr) -> str:
    """Ostatni człon bazy klasy: `Name` albo atrybut `modul.Nazwa`."""
    if isinstance(baza, ast.Name):
        return baza.id
    if isinstance(baza, ast.Attribute):
        return baza.attr
    return ""


def _klasy_wyjatkow_z_ast(korzen: Path) -> list[tuple[str, int, str]]:
    """Definicje klas dziedziczących po BaseException: (plik rel., linia, nazwa)."""
    wynik = []
    for sciezka in _wszystkie_pliki_py(korzen):
        wzgledna = sciezka.relative_to(korzen).as_posix()
        for wezel in ast.walk(_parsuj(sciezka)):
            if not isinstance(wezel, ast.ClassDef):
                continue
            if any(
                _ostatni_czlon(baza) in _KORZENIE_WYJATKOW
                or _ostatni_czlon(baza).endswith("Error")
                for baza in wezel.bases
            ):
                wynik.append((wzgledna, wezel.lineno, wezel.name))
    return wynik


def _lapane_nazwy(drzewo: ast.Module) -> set[str]:
    """Nazwy klas łapanych po nazwie: `except` (też krotki) oraz
    `isinstance`/`issubclass` na drugim argumencie."""
    lapane: set[str] = set()

    def nazwy(wyrazenie: ast.expr | None) -> None:
        if isinstance(wyrazenie, ast.Name):
            lapane.add(wyrazenie.id)
        elif isinstance(wyrazenie, ast.Attribute):
            lapane.add(wyrazenie.attr)
        elif isinstance(wyrazenie, ast.Tuple):
            for element in wyrazenie.elts:
                nazwy(element)

    for wezel in ast.walk(drzewo):
        if isinstance(wezel, ast.ExceptHandler):
            nazwy(wezel.type)
        elif (
            isinstance(wezel, ast.Call)
            and isinstance(wezel.func, ast.Name)
            and wezel.func.id in ("isinstance", "issubclass")
            and len(wezel.args) == 2
        ):
            nazwy(wezel.args[1])
    return lapane


def _naruszenia_20(korzen: Path) -> list[str]:
    """Klasy błędów poza porządkiem: w `bledy.py` tylko lista dziedzin,
    klas z polami i baza. Poza `bledy.py` nazwa z tej listy to naruszenie
    zawsze, nawet z łapaczem, bo łapacz liczy się po nazwie i nie odróżni
    drugiej klasy o tej samej nazwie. Pozostałe klasy: lista poza
    taksonomią albo łapacz w tym samym drzewie."""
    dziedziny = _DZIEDZINY | _Z_POLAMI | {"BladProgramuError"}
    lapacze: set[str] = set()
    for sciezka in _wszystkie_pliki_py(korzen):
        lapacze |= _lapane_nazwy(_parsuj(sciezka))
    naruszenia = []
    for wzgledna, linia, nazwa in _klasy_wyjatkow_z_ast(korzen):
        pelna = f"{wzgledna}:{linia}"
        if wzgledna == "bledy.py":
            if nazwa not in dziedziny:
                naruszenia.append(
                    f"{pelna}: klasa w `bledy.py` poza listą dziedzin, klas z polami i bazą"
                )
            continue
        if nazwa in dziedziny:
            naruszenia.append(f"{pelna}: nazwa dziedziny błędu poza `bledy.py`")
            continue
        if nazwa in _POZA:
            continue
        if nazwa not in lapacze:
            naruszenia.append(f"{pelna}: klasa błędu poza listą dziedzin bez łapacza")
    return naruszenia


def test_regula_20_klasy_bledow_sa_na_liscie_albo_maja_lapacza():
    """Każda klasa wyjątku w pakiecie jest klasą dziedzin albo klasą z
    polami z list w `bledy.py`, stoi na liście poza taksonomią, albo ma
    miejsce w produkcji, które ją łapie po nazwie (`except` albo
    `isinstance`). Nowa odmowa programu bez miejsca w taksonomii czerwieni
    ten test zamiast po cichu rosnąć jako kolejna klasa-zdanie. Przypadki
    odrzucane (klasa bez łapacza, nazwa dziedziny poza `bledy.py`, klasa w `bledy.py` poza listą) są w
    `test_regula_20_mutacja_czerwieni`."""
    naruszenia = _naruszenia_20(PACKAGE_ROOT)
    assert not naruszenia, "Klasy błędów poza porządkiem:\n  " + "\n  ".join(naruszenia)


@pytest.mark.parametrize(
    ("plik", "tresc"),
    [
        ("uslugi/proba.py", "class ProbnyBladError(Exception):\n    pass\n"),
        ("bledy.py", "class ProbnyBladError(Exception):\n    pass\n"),
        ("uslugi/xbledy.py", "class KsiegiError(Exception):\n    pass\n"),
        (
            "uslugi/proba.py",
            "class KsiegiError(Exception):\n    pass\n\ntry:\n    pass\nexcept KsiegiError:\n    pass\n",
        ),
    ],
)
def test_regula_20_mutacja_czerwieni(tmp_path, plik, tresc):
    korzen = _drzewo_tymczasowe(tmp_path, {plik: tresc})
    assert len(_naruszenia_20(korzen)) == 1, _naruszenia_20(korzen)


def test_regula_20_przepuszcza_liste_i_lapacza(tmp_path):
    """Druga strona dowodu: dziedzina z listy w `bledy.py`, klasa z listy
    poza taksonomią i klasa łapana po nazwie w tym samym drzewie przechodzą.
    Łapacz jest w drzewie tymczasowym, nie w produkcji, więc test nie zależy
    od tego, co produkcja łapie."""
    korzen = _drzewo_tymczasowe(
        tmp_path,
        {
            "bledy.py": "class RozliczenieError(Exception):\n    pass\n",
            "klienci/proba.py": "class OdmowaSerweraError(Exception):\n    pass\n",
            "uslugi/proba.py": "class ProbaLapanaError(Exception):\n    pass\n",
            "__main__.py": "try:\n    pass\nexcept ProbaLapanaError:\n    pass\n",
        },
    )
    assert _naruszenia_20(korzen) == [], _naruszenia_20(korzen)

# Reguła 21: serwer MCP (`eliczydlo mcp`) czyta wyłącznie odczyty
#
# Serwer MCP jest konsumentem adapterów `klienci/polecenia.py`. Rejestr
# narzędzi trzyma nazwy adapterów, a funkcję bierze `getattr` dopiero przy
# wywołaniu. Reguła pilnuje dwóch rzeczy: każdy adapter z rejestru leży na
# `klienci.zdalne.ODCZYTY_LOKALNE` i nie na liście zapisów, a moduł serwera
# importuje tylko to, czego odczyt potrzebuje. Narzędzie zapisu dopisane do
# rejestru albo import kolejki czerwieni tę regułę.
# ---------------------------------------------------------------------

_MCP_SERWER = PACKAGE_ROOT / "mcp" / "serwer.py"

#: Moduły pakietu, które serwer MCP może importować. Funkcje domenowe idą
#: wyłącznie przez `klienci.polecenia`, a nazwy adapterów muszą być na liście
#: odczytów (`_naruszenia_atrybutow_polecenia`).
_MCP_DOZWOLONE_MODULY: frozenset[str] = frozenset(
    {
        "eliczydlo.bledy",
        "eliczydlo.core.config",
        "eliczydlo.core.kontekst",
        "eliczydlo.klienci.polecenia",
        "eliczydlo.klienci.sesja",
        "eliczydlo.klienci.zdalne",
        "eliczydlo.uslugi.wejscie",
    }
)
#: `from X import Y`, gdzie X jest pakietem, bierze podmoduł `X.Y` (np.
#: `from eliczydlo.klienci import polecenia`), więc tam sprawdza się `X.Y`.
_MCP_PAKIETY: frozenset[str] = frozenset(
    {"eliczydlo", "eliczydlo.core", "eliczydlo.klienci", "eliczydlo.uslugi"}
)


def _naruszenia_importow_mcp(drzewo: ast.Module) -> list[str]:
    naruszenia = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            cele = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module in _MCP_PAKIETY:
                cele = [f"{node.module}.{alias.name}" for alias in node.names]
            else:
                cele = [node.module]
        else:
            continue
        for cel in cele:
            pakietowy = cel == "eliczydlo" or cel.startswith("eliczydlo.")
            if pakietowy and cel not in _MCP_DOZWOLONE_MODULY:
                naruszenia.append(f"linia {node.lineno}: import {cel}")
    return naruszenia


def _zapis_nazwy(wezel: ast.expr) -> str | None:
    """`a.b.c` jako napis, gdy węzeł to łańcuch nazw i atrybutów."""
    if isinstance(wezel, ast.Name):
        return wezel.id
    if isinstance(wezel, ast.Attribute):
        czesc = _zapis_nazwy(wezel.value)
        return None if czesc is None else f"{czesc}.{wezel.attr}"
    return None


def _nazwy_modulu(drzewo: ast.Module, nazwa: str) -> set[str]:
    """Nazwy, pod którymi moduł sięga do `klienci.<nazwa>`: sama nazwa, pełna
    ścieżka oraz aliasy importu (`from eliczydlo.klienci import polecenia as p`,
    `import eliczydlo.klienci.polecenia as p`)."""
    pelna = f"eliczydlo.klienci.{nazwa}"
    nazwy = {nazwa, pelna}
    for node in ast.walk(drzewo):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "eliczydlo.klienci":
                nazwy.update(a.asname for a in node.names if a.name == nazwa and a.asname)
        elif isinstance(node, ast.Import):
            nazwy.update(a.asname for a in node.names if a.name == pelna and a.asname)
    return nazwy


def _naruszenia_atrybutow_polecenia(drzewo: ast.Module, odczyty: frozenset[str]) -> list[str]:
    """Adapter spoza `odczyty` wzięty przez `klienci.polecenia` na cztery sposoby: atrybut
    (także pod aliasem), `getattr(polecenia, "X")` ze stałym napisem, `from
    eliczydlo.klienci.polecenia import X`. `getattr` z nazwą ze zmiennej nie jest
    naruszeniem: nazwę sprawdza runtime w `_adapter_odczytu`."""
    nazwy = _nazwy_modulu(drzewo, "polecenia")
    naruszenia: list[str] = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Attribute):
            if node.attr not in odczyty and _zapis_nazwy(node.value) in nazwy:
                naruszenia.append(f"linia {node.lineno}: polecenia.{node.attr}")
        elif isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and _zapis_nazwy(node.args[0]) in nazwy
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value not in odczyty
            ):
                naruszenia.append(
                    f"linia {node.lineno}: getattr(polecenia, {node.args[1].value!r})"
                )
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "eliczydlo.klienci.polecenia":
                naruszenia.extend(
                    f"linia {node.lineno}: from eliczydlo.klienci.polecenia import {a.name}"
                    for a in node.names
                    if a.name not in odczyty
                )
    return naruszenia


#: Z `klienci.sesja` serwer bierze wyłącznie otwarcie do odczytu. `otworz_baze`
#: migruje i zakłada plik, `migruj_z_zrzutem` zmienia bazę, więc moduł nie wchodzi
#: w całości jak `polecenia` w przykładzie z regułą 21.
_MCP_SESJA_DOZWOLONE: frozenset[str] = frozenset({"otworz_baze_do_odczytu"})


def _naruszenia_atrybutow_sesji(drzewo: ast.Module) -> list[str]:
    """Funkcja `klienci.sesja` spoza `_MCP_SESJA_DOZWOLONE`: atrybut (także pod
    aliasem), `getattr(sesja, "X")` ze stałym napisem albo `from
    eliczydlo.klienci.sesja import X`."""
    nazwy = _nazwy_modulu(drzewo, "sesja")
    naruszenia: list[str] = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Attribute):
            if node.attr not in _MCP_SESJA_DOZWOLONE and _zapis_nazwy(node.value) in nazwy:
                naruszenia.append(f"linia {node.lineno}: sesja.{node.attr}")
        elif isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and _zapis_nazwy(node.args[0]) in nazwy
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value not in _MCP_SESJA_DOZWOLONE
            ):
                naruszenia.append(f"linia {node.lineno}: getattr(sesja, {node.args[1].value!r})")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "eliczydlo.klienci.sesja":
                naruszenia.extend(
                    f"linia {node.lineno}: from eliczydlo.klienci.sesja import {a.name}"
                    for a in node.names
                    if a.name not in _MCP_SESJA_DOZWOLONE
                )
    return naruszenia


def _naruszenia_serwera(drzewo: ast.Module, odczyty: frozenset[str]) -> list[str]:
    """Wszystko, czego reguła 21 pilnuje w `mcp/serwer.py`: importy, adaptery
    `polecenia` i funkcje `sesja`."""
    return (
        _naruszenia_importow_mcp(drzewo)
        + _naruszenia_atrybutow_polecenia(drzewo, odczyty)
        + _naruszenia_atrybutow_sesji(drzewo)
    )


def _naruszenia_rejestru_mcp(narzedzia, odczyty, zapisy) -> list[str]:
    nazwy = [narzedzie.nazwa for narzedzie in narzedzia]
    naruszenia = [
        f"narzędzie „{nazwa}” zdublowane"
        for nazwa in sorted({n for n in nazwy if nazwy.count(n) > 1})
    ]
    for narzedzie in narzedzia:
        if narzedzie.adapter not in odczyty or narzedzie.adapter in zapisy:
            naruszenia.append(
                f"{narzedzie.nazwa} -> {narzedzie.adapter}: adapter nie jest odczytem lokalnym"
            )
    return naruszenia


def test_regula_21_serwer_importuje_tylko_odczyty():
    """Reguła 21: `mcp/serwer.py` nie importuje kolejki ani modułu spoza
    `_MCP_DOZWOLONE_MODULY`, a `polecenia.X` tylko dla odczytów lokalnych.

    MUTACJA-DOWOD: `from eliczydlo.uslugi import kolejka` albo
    `polecenia.dodaj_rachunek` w `mcp/serwer.py` — przypadki
    `test_regula_21_mutacja_czerwieni`."""
    from eliczydlo.klienci import zdalne

    drzewo = _parsuj(_MCP_SERWER)
    naruszenia = _naruszenia_serwera(drzewo, zdalne.ODCZYTY_LOKALNE)
    assert not naruszenia, "Serwer MCP sięga poza odczyty:\n  " + "\n  ".join(naruszenia)


def test_regula_21_rejestr_narzedzi_tylko_odczyty_lokalne():
    """Reguła 21: każde narzędzie z `NARZEDZIA` wskazuje adapter z
    `ODCZYTY_LOKALNE`, a żaden nie jest adapterem zapisu.

    MUTACJA-DOWOD: dopisanie `NarzedzieOdczytu(..., "dodaj_rachunek", ...)` do
    `NARZEDZIA` w `mcp/serwer.py` czerwieni ten test."""
    from eliczydlo.klienci import zdalne
    from eliczydlo.mcp import serwer

    naruszenia = _naruszenia_rejestru_mcp(serwer.NARZEDZIA, zdalne.ODCZYTY_LOKALNE, zdalne.ZAPISY)
    assert not naruszenia, "Rejestr narzędzi MCP poza odczytami:\n  " + "\n  ".join(naruszenia)


@pytest.mark.parametrize(
    "tresc",
    [
        "from eliczydlo.uslugi import kolejka\n",
        "import eliczydlo.uslugi.kolejka\n",
        "from eliczydlo.klienci import polecenia\n\n\ndef zapisz():\n    return polecenia.dodaj_rachunek\n",
        "from eliczydlo.klienci import polecenia as p\n\n\ndef zapisz():\n    return p.dodaj_rachunek\n",
        "import eliczydlo.klienci.polecenia as p\n\n\ndef zapisz():\n    return p.dodaj_rachunek\n",
        "from eliczydlo.klienci import polecenia\n\n\ndef zapisz():\n    return getattr(polecenia, 'dodaj_rachunek')\n",
        "from eliczydlo.klienci.polecenia import dodaj_rachunek\n",
        "from eliczydlo.klienci import sesja\n\n\ndef zapisz(cfg):\n    return sesja.otworz_baze(cfg, zrodlo='cli', tryb_migracji='migruj')\n",
        "from eliczydlo.klienci import sesja as s\n\n\ndef zapisz(cfg):\n    return s.migruj_z_zrzutem(cfg, zrodlo='cli')\n",
        "import eliczydlo.klienci.sesja as s\n\n\ndef zapisz(cfg):\n    return getattr(s, 'otworz_baze')\n",
        "from eliczydlo.klienci.sesja import otworz_baze\n",
    ],
)
def test_regula_21_mutacja_czerwieni(tresc):
    from eliczydlo.klienci import zdalne

    drzewo = ast.parse(tresc)
    naruszenia = _naruszenia_serwera(drzewo, zdalne.ODCZYTY_LOKALNE)
    assert naruszenia, tresc


def test_regula_21_rejestr_mutacja_czerwieni():
    from eliczydlo.klienci import zdalne
    from eliczydlo.mcp import serwer

    zapis = serwer.NarzedzieOdczytu("zapisz_rachunek", "dodaj_rachunek", "Dodaje rachunek.")
    assert _naruszenia_rejestru_mcp((zapis,), zdalne.ODCZYTY_LOKALNE, zdalne.ZAPISY)


def test_regula_21_przepuszcza_odczyty():
    from eliczydlo.klienci import zdalne

    drzewo = ast.parse(
        "from eliczydlo.klienci import polecenia, sesja\n"
        "from eliczydlo.core import config as core_config\n"
        "from eliczydlo.bledy import BladProgramuError\n\n\n"
        "def czytaj(nazwa):\n"
        "    return polecenia.pobierz_dane_pulpitu_z_kopii, getattr(polecenia, nazwa)\n"
    )
    assert _naruszenia_importow_mcp(drzewo) == []
    assert _naruszenia_atrybutow_polecenia(drzewo, zdalne.ODCZYTY_LOKALNE) == []
    assert _naruszenia_atrybutow_sesji(
        ast.parse(
            "from eliczydlo.klienci import sesja\n\n\ndef czytaj(cfg):\n"
            "    return sesja.otworz_baze_do_odczytu(cfg)\n"
        )
    ) == []


# ---------------------------------------------------------------------
# Reguła 8, lustro dla JPK_KR_PD: dokument jest tylko dla spółki z o.o.
# JDG (KPiR) dostaje odmowę W USŁUDZE, przed jakimkolwiek odczytem ksiąg
# i zapisem, tak jak spółka przed funkcjami KPiR. Bez tego lustra brama
# mogłaby zniknąć z `uslugi.jpk_kr_pd` i żaden test by tego nie zauważył.
# ---------------------------------------------------------------------

#: Funkcje `uslugi.jpk_kr_pd` pod bramą spółki: każda odmawia JDG.
_R8_JPK_KR_PD_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    "generuj": lambda cfg, conn: uslugi_jpk_kr_pd.generuj(
        cfg, conn, 1, kontekst=kontekst_testowy("reguła 8 JPK_KR_PD")
    ),
    "potwierdz_zera": lambda cfg, conn: uslugi_jpk_kr_pd.potwierdz_zera(
        cfg, conn, 1, ["K_1"], kontekst=kontekst_testowy("reguła 8 JPK_KR_PD")
    ),
    "potwierdz_zakres": lambda cfg, conn: uslugi_jpk_kr_pd.potwierdz_zakres(
        cfg, conn, 1, ["zalacznik_3"], kontekst=kontekst_testowy("reguła 8 JPK_KR_PD")
    ),
    "stan_zer": lambda cfg, conn: uslugi_jpk_kr_pd.stan_zer(cfg, conn, 1),
    "podglad_zapisanego": lambda cfg, conn: uslugi_jpk_kr_pd.podglad_zapisanego(cfg, conn, 1),
    "sciezka_zapisanego": lambda cfg, conn: uslugi_jpk_kr_pd.sciezka_zapisanego(cfg, conn, 1),
}

#: Funkcje publiczne `uslugi.jpk_kr_pd` BEZ bramy, z powodem.
_R8_JPK_KR_PD_BEZ_BRAMY: dict[str, str] = {
    "podglad_z_bajtow": "podgląd bajtów wskazanego pliku; nie czyta ksiąg ani bazy",
    "podmiot_firmy": "dane podmiotu z config.toml [firma] (nagłówek JPK_KR_PD i CIT-8E); nie czyta ksiąg ani bazy",
}


@pytest.fixture
def jdg_r8(tmp_path: Path):
    """Syntetyczny JDG na KPiR, założony procedurą startu jak `spolka_r8`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("reguła 8: założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Reguła 8 JDG",
        data_rozpoczecia=_R8_START,
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


@pytest.mark.parametrize("nazwa", sorted(_R8_JPK_KR_PD_POD_BRAMA))
def test_regula_8_jpk_kr_pd_odmawia_jdg_przed_odczytem_i_zapisem(nazwa, jdg_r8):
    cfg, conn = jdg_r8
    przed = _stan_bazy(conn)

    with pytest.raises(KsiegiError) as blad:
        _R8_JPK_KR_PD_POD_BRAMA[nazwa](cfg, conn)

    assert blad.value.kod == "ksiegi.jpk_kr_pd_tor_kpir"
    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła JDG, ale ZMIENIŁA stan bazy: brama musi paść PRZED zapisem."
    )


def test_regula_8_jpk_kr_pd_listy_wyczerpuja_publiczne_funkcje():
    publiczne = _publiczne(uslugi_jpk_kr_pd)
    opisane = set(_R8_JPK_KR_PD_POD_BRAMA) | set(_R8_JPK_KR_PD_BEZ_BRAMY)
    assert publiczne == opisane, (
        "Nowa publiczna funkcja `uslugi.jpk_kr_pd` musi trafić do jednej z list "
        f"reguły 8 (różnica: {sorted(publiczne ^ opisane)})."
    )


# ---------------------------------------------------------------------
# Reguła 8, kartoteka statusu VAT spółki (`uslugi.vat_spolki`): kartoteka jest
# tylko dla spółki z o.o. JDG ma status VAT w profilu podatkowym (PIT), więc
# dostaje odmowę W USŁUDZE, przed odczytem i zapisem. Nowa funkcja publiczna
# tego modułu musi trafić do jednej z list.
# ---------------------------------------------------------------------

#: Funkcje `uslugi.vat_spolki` pod bramą spółki: każda odmawia JDG.
_R8_VAT_SPOLKI_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    "ustal": lambda cfg, conn: uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 VAT spółki"),
        obowiazuje_od=_R8_START,
        status_vat="zwolniony",
        podstawa="reguła 8",
    ),
    "popraw": lambda cfg, conn: uslugi_vat_spolki.popraw(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 VAT spółki: poprawa"),
        obowiazuje_od=_R8_START,
        status_vat="zwolniony",
        podstawa="reguła 8",
        powod="reguła 8",
    ),
    "dane": lambda cfg, conn: uslugi_vat_spolki.dane(cfg, conn, dzisiaj=_R8_START),
    "rada_metody_jpk": lambda cfg, conn: uslugi_vat_spolki.rada_metody_jpk(
        cfg, conn, pierwszy=_R8_START, ostatni=_R8_START
    ),
}

#: Funkcje publiczne `uslugi.vat_spolki` BEZ bramy, z powodem.
_R8_VAT_SPOLKI_BEZ_BRAMY: dict[str, str] = {
    "zakres_jpk": "liczy same daty okresu JPK, nie czyta bazy ani konfiguracji",
}


@pytest.mark.parametrize("nazwa", sorted(_R8_VAT_SPOLKI_POD_BRAMA))
def test_regula_8_vat_spolki_odmawia_jdg_przed_odczytem_i_zapisem(nazwa, jdg_r8):
    cfg, conn = jdg_r8
    przed = _stan_bazy(conn)

    with pytest.raises(KonfiguracjaError) as blad:
        _R8_VAT_SPOLKI_POD_BRAMA[nazwa](cfg, conn)

    assert blad.value.kod == "konfiguracja.forma_prawna_bez_ksieg"
    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła JDG, ale ZMIENIŁA stan bazy: brama musi paść PRZED zapisem."
    )


def test_regula_8_vat_spolki_przepuszcza_spolke(spolka_r8):
    cfg, conn = spolka_r8

    kartoteka_id = uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("reguła 8 VAT spółki: zapis"),
        obowiazuje_od=_R8_START,
        status_vat="zwolniony",
        podstawa="reguła 8: zwolnienie z art. 113",
    )

    assert kartoteka_id >= 1
    assert [w[2] for w in uslugi_vat_spolki.dane(cfg, conn, dzisiaj=_R8_START).wiersze] == ["zwolniony"]


def test_regula_8_vat_spolki_listy_wyczerpuja_publiczne_funkcje():
    publiczne = _publiczne(uslugi_vat_spolki)
    opisane = set(_R8_VAT_SPOLKI_POD_BRAMA) | set(_R8_VAT_SPOLKI_BEZ_BRAMY)
    assert publiczne == opisane, (
        "Nowa publiczna funkcja `uslugi.vat_spolki` musi trafić do jednej z list "
        f"reguły 8 (różnica: {sorted(publiczne ^ opisane)})."
    )


# ---------------------------------------------------------------------
# Wspólnik: dywidenda, odsetki od pożyczki wspólnika i pożyczka między spółką a wspólnikiem są
# tylko dla spółki z o.o. JDG dostaje odmowę W USŁUDZE, przed wyliczeniem podatku i przed zapisem.
# Nowa funkcja publiczna tych modułów musi trafić do listy.
# ---------------------------------------------------------------------

#: Funkcje `uslugi.dywidenda` i `uslugi.pozyczka_wspolnika` pod bramą spółki: każda odmawia JDG.
_WSPOLNIK_POD_BRAMA: dict[str, Callable[[Konfiguracja, sqlite3.Connection], object]] = {
    "dywidenda.wyplaty_wspolnikow": lambda cfg, conn: uslugi_dywidenda.wyplaty_wspolnikow(cfg, conn, 2026),
    "dywidenda.wpisy_wspolnikow": lambda cfg, conn: uslugi_dywidenda.wpisy_wspolnikow(cfg, conn, rok=2027),
    "dywidenda.wplaty_do_terminu": lambda cfg, conn: uslugi_dywidenda.wplaty_do_terminu(
        cfg, conn, od=date(2027, 1, 1)
    ),
    "dywidenda.usun_wpis": lambda cfg, conn: uslugi_dywidenda.usun_wpis(
        cfg,
        conn,
        kontekst=kontekst_testowy("wspólnik: usunięcie wpisu"),
        tabela="dywidenda",
        wpis_id=1,
    ),
    "dywidenda.wyplaty_wspolnikow_miedzy": lambda cfg, conn: uslugi_dywidenda.wyplaty_wspolnikow_miedzy(
        cfg, conn, date(2026, 1, 1), date(2026, 12, 31)
    ),
    "dywidenda.zapisz_dywidende": lambda cfg, conn: uslugi_dywidenda.zapisz_dywidende(
        cfg,
        conn,
        kontekst=kontekst_testowy("wspólnik: dywidenda"),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=_R8_START,
        dzien_dywidendy=date(2027, 1, 2),
        kwota=Decimal("10000"),
        data_wyplaty=date(2027, 1, 15),
    ),
    "dywidenda.zapisz_odsetki_wspolnika": lambda cfg, conn: uslugi_dywidenda.zapisz_odsetki_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("wspólnik: odsetki"),
        wspolnik="Wspólnik Pierwszy",
        kwota=Decimal("5000"),
        data_wyplaty=date(2027, 3, 10),
    ),
    "dywidenda.wpis_dywidendy": lambda cfg, conn: uslugi_dywidenda.wpis_dywidendy(cfg, conn, 1),
    "dywidenda.stan_ryczaltu": lambda cfg, conn: uslugi_dywidenda.stan_ryczaltu(
        cfg, conn, na_dzien=date(2027, 7, 15), rok=2027
    ),
    "dywidenda.podzialy_zysku_ryczaltu": lambda cfg, conn: uslugi_dywidenda.podzialy_zysku_ryczaltu(
        cfg, conn, rok=2027
    ),
    "pozyczka_wspolnika.zapisz_pozyczke_wspolnika": lambda cfg, conn: uslugi_pozyczka.zapisz_pozyczke_wspolnika(
        cfg,
        conn,
        kontekst=kontekst_testowy("wspólnik: pożyczka"),
        kierunek=pcc.POZYCZKA_OD_WSPOLNIKA,
        wspolnik="Wspólnik Pierwszy",
        data=date(2027, 3, 10),
        kwota=Decimal("20000"),
    ),
    "pozyczka_wspolnika.lista": lambda cfg, conn: uslugi_pozyczka.lista(cfg, conn),
    "pozyczka_wspolnika.usun": lambda cfg, conn: uslugi_pozyczka.usun(
        cfg,
        conn,
        kontekst=kontekst_testowy("wspólnik: usunięcie pożyczki"),
        wpis_id=1,
    ),
}


#: Funkcje `uslugi.dywidenda` BEZ bramy, z powodem. `lata_z_pit` przyjmuje tylko połączenie: czyta lata z pobranym
#: PIT, które skrzynka wlicza do PIT-8AR każdego płatnika, także zleceniodawcy JDG. Tabele dywidend i odsetek
#: są puste dla JDG, bo zapisy odmawiają jej bramą, więc odmowa nie miałaby czego chronić, a zepsułaby skrzynkę.
_WSPOLNIK_BEZ_BRAMY: dict[str, str] = {
    "dywidenda.lata_z_pit": "odczyt lat PIT-8AR z tabel wspólnika; skrzynka czyta go dla każdego płatnika",
}


def test_wspolnik_bez_bramy_nie_odmawia_jdg(jdg_r8):
    _, conn = jdg_r8
    assert uslugi_dywidenda.lata_z_pit(conn) == frozenset()


@pytest.mark.parametrize("nazwa", sorted(_WSPOLNIK_POD_BRAMA))
def test_wspolnik_odmawia_jdg_przed_wyliczeniem_i_zapisem(nazwa, jdg_r8):
    cfg, conn = jdg_r8
    przed = _stan_bazy(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _WSPOLNIK_POD_BRAMA[nazwa](cfg, conn)

    assert blad.value.kod == "place.wspolnik_tylko_spolka"
    assert _stan_bazy(conn) == przed, (
        f"`{nazwa}` odmówiła JDG, ale ZMIENIŁA stan bazy: brama musi paść PRZED zapisem."
    )


def test_wspolnik_listy_wyczerpuja_publiczne_funkcje():
    publiczne = {f"dywidenda.{n}" for n in _publiczne(uslugi_dywidenda)} | {
        f"pozyczka_wspolnika.{n}" for n in _publiczne(uslugi_pozyczka)
    }
    opisane = set(_WSPOLNIK_POD_BRAMA) | set(_WSPOLNIK_BEZ_BRAMY)
    assert publiczne == opisane, (
        "Nowa publiczna funkcja `uslugi.dywidenda` albo `uslugi.pozyczka_wspolnika` musi trafić "
        f"do listy pod bramą albo do listy bez bramy wspólnika (różnica: {sorted(publiczne ^ opisane)})."
    )


# Panel „Kartoteka statusu VAT spółki” jest tylko na ekranie VAT i JPK (tor obu ksiąg,
# a panel sam chowa się u JDG). Każdy nowy ekran z tym panelem to wpis tutaj.
_R8_EKRANY_Z_PANELEM_VAT_SPOLKI: dict[str, str] = {
    "vat_jpk": "oba",
}


def _moduly_osadzajace_panel_vat_spolki(korzen: Path) -> set[str]:
    """Moduły `gui/screens/*.py`, które tworzą `PanelKartotekiVatSpolki(...)` (AST, po nazwie)."""
    znalezione: set[str] = set()
    for sciezka in sorted((korzen / "gui" / "screens").glob("*.py")):
        for wezel in ast.walk(_parsuj(sciezka)):
            if (
                isinstance(wezel, ast.Call)
                and isinstance(wezel.func, ast.Name)
                and wezel.func.id == "PanelKartotekiVatSpolki"
            ):
                znalezione.add(sciezka.stem)
    return znalezione


def test_regula_8_panel_vat_spolki_osadzony_tylko_w_ekranach_z_listy():
    from eliczydlo.web import ekrany_gui

    assert _moduly_osadzajace_panel_vat_spolki(PACKAGE_ROOT) == set(_R8_EKRANY_Z_PANELEM_VAT_SPOLKI)
    for klucz, tor in _R8_EKRANY_Z_PANELEM_VAT_SPOLKI.items():
        assert ekrany_gui.ekran(klucz).tor == tor, klucz


# ---------------------------------------------------------------------
# Reguła 22: panel „DRA i RCA płatnika” osadza tylko ekrany z listy imiennej,
# a jeden z nich jest w torze obu ksiąg
#
# Ekran Podatki jest w torze KPiR, więc bez ekranu w torze obu ksiąg spółka
# nie składałaby DRA i RCA płatnika za miesiąc z osobami zgłoszonymi. Nowy ekran
# z panelem to nowy wpis w tej liście, a nie `if` po formie prawnej w kliencie.
# ---------------------------------------------------------------------

#: Klucz ekranu -> tor (wartości `TOR_KPIR` i `TOR_OBA` z `web/ekrany_gui.py`).
_R22_EKRANY_Z_PANELEM: dict[str, str] = {
    # Podatki to ekran PIT-u osoby fizycznej (tor JDG). Spółka cywilna nie ma go w nawigacji,
    # a panel DRA i RCA ma ten sam ekran na torze obu ksiąg (`dra_rca_platnika`).
    "podatki": "jdg",
    "dra_rca_platnika": "oba",
}


def _moduly_osadzajace_panel(korzen: Path) -> set[str]:
    """Moduły `gui/screens/*.py`, które wołają `PanelDraRcaPlatnika(...)` (AST, po nazwie)."""
    znalezione: set[str] = set()
    for sciezka in sorted((korzen / "gui" / "screens").glob("*.py")):
        for wezel in ast.walk(_parsuj(sciezka)):
            if (
                isinstance(wezel, ast.Call)
                and isinstance(wezel.func, ast.Name)
                and wezel.func.id == "PanelDraRcaPlatnika"
            ):
                znalezione.add(sciezka.stem)
    return znalezione


def test_regula_22_panel_dra_rca_osadza_tylko_ekrany_z_listy():
    assert _moduly_osadzajace_panel(PACKAGE_ROOT) == set(_R22_EKRANY_Z_PANELEM), (
        "Panel „DRA i RCA płatnika” osadzony w ekranie spoza listy reguły 22 "
        "(dopisz ekran do `_R22_EKRANY_Z_PANELEM` razem z jego torem)."
    )


def test_regula_22_ekran_z_panelem_w_torze_obu_ksiag():
    from eliczydlo.web import ekrany_gui

    for klucz, tor in _R22_EKRANY_Z_PANELEM.items():
        assert ekrany_gui.ekran(klucz).tor == tor, klucz
    assert ekrany_gui.TOR_OBA in _R22_EKRANY_Z_PANELEM.values(), (
        "Żaden ekran z panelem nie jest w torze obu ksiąg: spółka nie złoży DRA i RCA płatnika."
    )


# ---------------------------------------------------------------------
# Reguła 23: moduły rejestru reguł, ryczałtu, kart sytuacji i błędów, które czyta czujka
# przepisów bez instalacji pakietu, importują tylko bibliotekę standardową
# i siebie nawzajem; blok `if TYPE_CHECKING` nie liczy się
# ---------------------------------------------------------------------

_R23_PLIKI = (
    "podatki/rejestr_regul.py",
    "podatki/ryczalt.py",
    "podatki/karty_sytuacji.py",
    "bledy.py",
    "__init__.py",
    "podatki/__init__.py",
)
#: Liście, z których wolno importować nazwy (`from eliczydlo.bledy import PodatkiError`).
_R23_LISCIE = (
    "eliczydlo.bledy",
    "eliczydlo.podatki.rejestr_regul",
    "eliczydlo.podatki.ryczalt",
    "eliczydlo.podatki.karty_sytuacji",
)
_R23_PAKIETY = ("eliczydlo", "eliczydlo.podatki")


def _naruszenia_23(korzen: Path) -> list[str]:
    naruszenia = []
    for wzgledna in _R23_PLIKI:
        sciezka = korzen / wzgledna
        if not sciezka.is_file():
            continue
        for modul in sorted(_importowane_moduly(_drzewo_runtime(_parsuj(sciezka)))):
            if modul.split(".")[0] in sys.stdlib_module_names or modul == "__future__":
                continue
            if modul in _R23_PAKIETY or any(_importuje(modul, lisc) for lisc in _R23_LISCIE):
                continue
            naruszenia.append(f"{wzgledna} -> {modul}")
    return naruszenia


def test_regula_23_moduly_czujki_tylko_stdlib_i_siebie():
    naruszenia = _naruszenia_23(PACKAGE_ROOT)
    assert not naruszenia, f"moduły czytane przez czujkę importują spoza stdlib i rejestru: {naruszenia}"


@pytest.mark.parametrize(
    ("plik", "tresc", "oczekiwane"),
    [
        ("podatki/ryczalt.py", "from eliczydlo.klienci import polecenia\n", "podatki/ryczalt.py -> eliczydlo.klienci"),
        ("bledy.py", "import httpx\n", "bledy.py -> httpx"),
        ("podatki/rejestr_regul.py", "from eliczydlo.core import config\n", "podatki/rejestr_regul.py -> eliczydlo.core"),
        ("__init__.py", "import requests\n", "__init__.py -> requests"),
    ],
)
def test_regula_23_mutacja_czerwieni(tmp_path, plik, tresc, oczekiwane):
    korzen = _drzewo_tymczasowe(tmp_path, {plik: tresc})
    naruszenia = _naruszenia_23(korzen)
    assert any(n.startswith(oczekiwane) for n in naruszenia), naruszenia


def test_regula_23_przepuszcza_liscie_stdlib_i_type_checking(tmp_path):
    korzen = _drzewo_tymczasowe(
        tmp_path,
        {
            "podatki/ryczalt.py": (
                "from __future__ import annotations\n\nfrom decimal import Decimal\n"
                "from eliczydlo.bledy import PodatkiError\n"
                "from eliczydlo.podatki import rejestr_regul as rr\n"
            ),
            "bledy.py": (
                "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n"
                "    from eliczydlo.core.config import Konfiguracja\n"
            ),
        },
    )
    assert _naruszenia_23(korzen) == []
