"""Spisy starych funkcji i poleceń: każdy wiersz modułu ma następcę albo powód, czemu znika.

Moduł używa tylko biblioteki standardowej, bo czyta go też test spisu funkcji, a zamknięcie
modułu ma działać bez starego programu.
"""

from __future__ import annotations

import ast
import csv
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

FORMY_NOWE: tuple[re.Pattern[str], ...] = (
    re.compile(r"operacja:[a-z0-9_]+(\.[a-z0-9_]+)+"),
    re.compile(r"pole:[a-z0-9_]+(\.[a-z0-9_]+)+"),
    re.compile(r"trasa:(GET|POST|PUT|PATCH|DELETE) /\S*"),
    re.compile(r"szablon:[a-z0-9_]+"),
    re.compile(r"okno:[a-z0-9_]+(\.[a-z0-9_]+)*"),
    re.compile(r"zbedne:\S.*"),
)

NAGLOWEK_FUNKCJI = ("stare", "okno", "strona", "nowe", "dowod", "modul")
NAGLOWEK_POLECEN = ("stare", "nowe", "powod", "modul")

# Polecenie nie ma dowodu w pliku: jego następca to operacja albo pole, a powodem jest tekst.
PREFIKS_POLECENIA = "polecenie:"


@dataclass(frozen=True, slots=True)
class StaraOperacja:
    stare: str
    modul: str
    nowe: str
    dowod: str
    powod: str


def wczytaj(funkcje: Path, polecenia: Path, moduly: tuple[str, ...]) -> tuple[StaraOperacja, ...]:
    """Wiersze obu spisów. Pusty `modul` przechodzi, bo braki zgłasza `braki`, a nie odczyt."""
    wynik = _czytaj(funkcje, NAGLOWEK_FUNKCJI, moduly, _funkcja)
    wynik += _czytaj(polecenia, NAGLOWEK_POLECEN, moduly, _polecenie)
    powtorki = sorted(klucz for klucz, ile in Counter(w.stare for w in wynik).items() if ile > 1)
    if powtorki:
        raise ValueError(f"powtórzone stare: {', '.join(powtorki)}")
    return wynik


def _czytaj(
    sciezka: Path,
    naglowek: tuple[str, ...],
    moduly: tuple[str, ...],
    zbuduj: Callable[[dict[str, str]], StaraOperacja],
) -> tuple[StaraOperacja, ...]:
    with sciezka.open(encoding="utf-8", newline="") as plik:
        wiersze = [w for w in csv.reader(plik, delimiter="\t", quoting=csv.QUOTE_NONE) if w]
    if not wiersze or tuple(wiersze[0]) != naglowek:
        raise ValueError(f"{sciezka.name}: zły nagłówek, oczekiwano {', '.join(naglowek)}")
    wynik: list[StaraOperacja] = []
    for numer, kolumny in enumerate(wiersze[1:], start=2):
        if len(kolumny) != len(naglowek):
            raise ValueError(f"{sciezka.name}:{numer}: {len(kolumny)} kolumn, oczekiwano {len(naglowek)}")
        dane = dict(zip(naglowek, kolumny, strict=True))
        if dane["modul"] and dane["modul"] not in moduly:
            raise ValueError(f"{sciezka.name}:{numer}: nieznany moduł {dane['modul']}")
        wynik.append(zbuduj(dane))
    return tuple(wynik)


def _funkcja(dane: dict[str, str]) -> StaraOperacja:
    return StaraOperacja(stare=dane["stare"], modul=dane["modul"], nowe=dane["nowe"], dowod=dane["dowod"], powod="")


def _polecenie(dane: dict[str, str]) -> StaraOperacja:
    return StaraOperacja(stare=dane["stare"], modul=dane["modul"], nowe=dane["nowe"], dowod="", powod=dane["powod"])


def test_istnieje(dowod: str, repo: Path) -> bool:
    """Czy `dowod` (`sciezka.py::funkcja`) wskazuje funkcję na najwyższym poziomie pliku w repozytorium."""
    plik_tekst, _, funkcja = dowod.partition("::")
    plik = repo / plik_tekst
    if not plik.is_file():
        return False
    try:
        drzewo = ast.parse(plik.read_text(encoding="utf-8"))
    except SyntaxError:
        # Plik z błędem składni nie uruchomi żadnego testu, więc dowód na niego nie wystarcza.
        return False
    return any(isinstance(w, (ast.FunctionDef, ast.AsyncFunctionDef)) and w.name == funkcja for w in drzewo.body)


def braki(
    modul: str, wiersze: tuple[StaraOperacja, ...], pola: Mapping[str, frozenset[str]], repo: Path
) -> tuple[str, ...]:
    """Opisy braków modułu. `pola` mapuje klucz operacji rejestru na nazwy jej pól."""
    wynik: list[str] = []
    bez_modulu = [w for w in wiersze if not w.modul]
    if bez_modulu:
        wynik.append(f"{len(bez_modulu)} wierszy spisu bez modułu, np. {bez_modulu[0].stare}")
    moje = [w for w in wiersze if w.modul == modul]
    if not moje:
        wynik.append("spis nie ma ani jednej starej operacji modułu")
    for wiersz in moje:
        wynik.extend(_braki_wiersza(wiersz, pola, repo))
    return tuple(wynik)


def _braki_wiersza(wiersz: StaraOperacja, pola: Mapping[str, frozenset[str]], repo: Path) -> list[str]:
    if wiersz.nowe and wiersz.powod:
        return [f"{wiersz.stare}: wypełnione nowe i powod, ma być jedno"]
    polecenie = wiersz.stare.startswith(PREFIKS_POLECENIA)
    wynik: list[str] = []
    if not wiersz.nowe and not wiersz.powod:
        wynik.append(f"{wiersz.stare}: brak następcy i powodu")
    for czesc in wiersz.nowe.split("; ") if wiersz.nowe else ():
        wynik.extend(_braki_czesci(wiersz.stare, czesc, polecenie, pola))
    if not polecenie:
        if not wiersz.dowod:
            wynik.append(f"{wiersz.stare}: brak testu w dowod")
        elif not test_istnieje(wiersz.dowod, repo):
            wynik.append(f"{wiersz.stare}: nie ma testu {wiersz.dowod}")
    return wynik


def _braki_czesci(stare: str, czesc: str, polecenie: bool, pola: Mapping[str, frozenset[str]]) -> list[str]:
    if not any(forma.fullmatch(czesc) for forma in FORMY_NOWE):
        return [f"{stare}: nieznana postać nowe {czesc}"]
    if polecenie and not czesc.startswith(("operacja:", "pole:")):
        # Polecenie przechodzi na operację albo pole, a trasy i okna należą do funkcji.
        return [f"{stare}: nieznana postać nowe {czesc}"]
    if czesc.startswith("operacja:"):
        klucz = czesc.removeprefix("operacja:")
        return [] if klucz in pola else [f"{stare}: operacji {klucz} nie ma w rejestrze"]
    if czesc.startswith("pole:"):
        klucz, _, pole = czesc.removeprefix("pole:").rpartition(".")
        if klucz not in pola:
            return [f"{stare}: operacji {klucz} nie ma w rejestrze"]
        if pole not in pola[klucz]:
            return [f"{stare}: operacja {klucz} nie ma pola {pole}"]
    return []
