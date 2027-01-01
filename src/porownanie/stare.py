"""Przebieg starego programu dla firmy testowej: zdarzenia i pytania wokół przełączenia.

Stary program zapisuje zdarzenia sprzed dnia przełączenia i odpowiada na pytania
`PRZY_PRZELACZENIU`. Potem jego baza jest kopiowana, a zapis trwa dalej i następują
pytania `NA_KONCU`. Wywołania starego programu przychodzą z adaptera modułu, bo
ekażdy moduł zna swoje operacje; ten plik układa kolejność i robi kopię.

`stary` to cała strona stara: zapisuje zdarzenia, kopiuje bazę i zapisuje odpowiedzi do `stary.json`.
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from porownanie.model import Chwila, Obserwacja, Odpowiedz, Pytanie, Srodowisko, Zdarzenie
from porownanie.strony import (
    PLIK_KOPII,
    PLIK_ODPOWIEDZI_STAREGO,
    adapter,
    konfiguracja,
    odpowiedz_firmy,
    wczytaj_firme,
)
from porownanie.zapis import zapisz

PLIK_STARA_BAZA = "stara.sqlite"


@dataclass(frozen=True, slots=True)
class Stary:
    """Dwie funkcje adaptera modułu po stronie starego programu."""

    wykonaj: Callable[[Srodowisko, Zdarzenie], None]
    odpowiedz: Callable[[Srodowisko, Pytanie], tuple[Obserwacja, ...]]


@dataclass(frozen=True, slots=True)
class OdpowiedzStarego:
    pytanie: Pytanie
    obserwacje: tuple[Obserwacja, ...]


@dataclass(frozen=True, slots=True)
class WynikStarego:
    kopia: Path
    przy_przelaczeniu: tuple[OdpowiedzStarego, ...]
    na_koncu: tuple[OdpowiedzStarego, ...]


def przebieg(
    s: Srodowisko,
    przelaczenie: date,
    zdarzenia: tuple[Zdarzenie, ...],
    pytania: tuple[Pytanie, ...],
    stary: Stary,
    kopia: Path,
) -> WynikStarego:
    """Zapisuje zdarzenia starym programem, kopiuje jego bazę i zbiera odpowiedzi.

    Zdarzenie z dniem wcześniejszym niż `przelaczenie` idzie przed kopią. Zdarzenie
    z dniem `przelaczenie` albo późniejszym idzie po kopii, bo dzień przełączenia
    już należy do nowego okresu. Pytania są w kolejności `nr` w swojej chwili.
    """
    if kopia.exists():
        # Nadpisana kopia byłaby cichą zmianą dowodu, więc odmowa przed jakimkolwiek zapisem.
        raise FileExistsError(f"Kopia starej bazy już istnieje: {kopia}")
    uporzadkowane = sorted(zdarzenia, key=lambda z: (z.dzien, z.nr))
    przed = tuple(z for z in uporzadkowane if z.dzien < przelaczenie)
    po = tuple(z for z in uporzadkowane if z.dzien >= przelaczenie)
    pytania_przy = _pytania(pytania, Chwila.PRZY_PRZELACZENIU)
    pytania_koniec = _pytania(pytania, Chwila.NA_KONCU)

    for z in przed:
        stary.wykonaj(s, z)
    odpowiedzi_przy = _odpowiedz(s, stary, pytania_przy)
    _kopiuj(s.baza, kopia)
    for z in po:
        stary.wykonaj(s, z)
    odpowiedzi_koniec = _odpowiedz(s, stary, pytania_koniec)
    return WynikStarego(kopia, odpowiedzi_przy, odpowiedzi_koniec)


def _pytania(pytania: tuple[Pytanie, ...], chwila: Chwila) -> tuple[Pytanie, ...]:
    return tuple(sorted((q for q in pytania if q.chwila is chwila), key=lambda q: q.nr))


def _odpowiedz(
    s: Srodowisko, stary: Stary, pytania: tuple[Pytanie, ...]
) -> tuple[OdpowiedzStarego, ...]:
    return tuple(OdpowiedzStarego(q, stary.odpowiedz(s, q)) for q in pytania)


def _kopiuj(zrodlo: Path, kopia: Path) -> None:
    # Źródło otwiera się tylko do odczytu, bo to baza starego programu. Kopia idzie przez
    # API kopii SQLite, a nie przez przepisanie pliku, żeby zmiany jeszcze w pliku `-wal`
    # trafiły do kopii.
    adres = zrodlo.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(adres, uri=True)) as wejscie,
        closing(sqlite3.connect(kopia)) as wyjscie,
    ):
        wejscie.backup(wyjscie)


def stary(firma: str, katalog: Path) -> None:
    """Zapisuje zdarzenia przed przełączeniem, kopiuje bazę starego programu i zapisuje odpowiedzi do `stary.json`.

    Zdarzenia z dniem przełączenia albo późniejszym idą po kopii. Odpowiedzi wszystkich chwil są w jednym pliku.
    """
    dane, przelaczenie = wczytaj_firme(firma)
    katalog.mkdir(parents=True, exist_ok=True)
    s = Srodowisko(
        katalog=katalog,
        baza=katalog / PLIK_STARA_BAZA,
        config=konfiguracja(katalog),
        dzien=przelaczenie,
    )
    wynik = przebieg(
        s,
        przelaczenie,
        dane.zdarzenia,
        dane.pytania,
        Stary(wykonaj=_wykonaj_stary, odpowiedz=_odpowiedz_stary),
        katalog / PLIK_KOPII,
    )
    zapisz(katalog / PLIK_ODPOWIEDZI_STAREGO, _odpowiedzi_stary(firma, wynik))


def _wykonaj_stary(s: Srodowisko, z: Zdarzenie) -> None:
    adapter(z.modul, "stary").wykonaj(s, z)


def _odpowiedz_stary(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    return adapter(q.modul, "stary").odpowiedz(s, q)


def _odpowiedzi_stary(firma: str, wynik: WynikStarego) -> tuple[Odpowiedz, ...]:
    return tuple(
        odpowiedz_firmy(firma, o.pytanie, o.obserwacje)
        for o in (*wynik.przy_przelaczeniu, *wynik.na_koncu)
    )
