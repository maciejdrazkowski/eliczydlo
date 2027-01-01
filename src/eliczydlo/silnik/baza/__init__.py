"""Otwieranie bazy i migrator.

Migracje to numerowane pliki SQL w `migracje/`. Każdy plik działa razem ze swoim wpisem
w `schemat_migracja` w jednej transakcji, a wydanego pliku nie wolno zmienić.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.odmowa import Odmowa

# Tabele STRICT działają od SQLite 3.37. Starsza biblioteka nie odczyta schematu.
NAJNIZSZA_WERSJA_SQLITE: tuple[int, int, int] = (3, 37, 0)

# Błąd otwarcia albo odczytu bazy. Warstwa strony łapie go przez tę nazwę, bo sama nie importuje sqlite3.
BladBazy = sqlite3.Error

MIGRACJE_DIR = Path(__file__).parent / "migracje"

# Pierwsza linia pliku oznacza przebudowę tabeli: wyłączone klucze obce i zdjęte wyzwalacze.
PRZEBUDOWA = "-- przebudowa"

_WZOR_NAZWY = re.compile(r"(\d{4})_[a-z0-9_]+\.sql")


@dataclass(frozen=True, slots=True)
class _Migracja:
    numer: int
    nazwa: str
    sha256: str
    tresc: str


def utworz_plik_wedlug_umaski(sciezka: Path) -> None:
    """Zakłada brakujący plik bazy z trybem 0666 minus umaska procesu. Istniejącego pliku nie rusza.

    SQLite zakłada nowy plik z trybem 0644, a przy umasce 0007 grupa nie dostaje wtedy zapisu: na serwerze
    baza wychodziła 0640 i proces z tej grupy nie mógł w niej pisać. Na Windows prawa plików działają inaczej,
    więc tam zostaje zwykłe zakładanie przez SQLite.
    """
    if sys.platform == "win32":
        return
    try:
        deskryptor = os.open(sciezka, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except OSError:
        # Brak katalogu albo praw zgłosi SQLite własnym błędem przy otwarciu, więc tu nic nie zakładamy.
        return
    os.close(deskryptor)


def otworz(sciezka: Path, *, tylko_odczyt: bool = False) -> sqlite3.Connection:
    """Otwiera połączenie z kluczami obcymi. Tylko odczyt wymusza tryb `ro` na poziomie SQLite."""
    if sqlite3.sqlite_version_info < NAJNIZSZA_WERSJA_SQLITE:
        raise Odmowa(
            kod="baza.sqlite_za_stary",
            komunikat=(
                f"Biblioteka SQLite {_tekst_wersji(sqlite3.sqlite_version_info)} jest za stara "
                "dla tego programu."
            ),
            co_dalej=(
                f"Zainstaluj SQLite w wersji {_tekst_wersji(NAJNIZSZA_WERSJA_SQLITE)} albo nowszej."
            ),
        )
    if tylko_odczyt:
        conn = sqlite3.connect(
            f"{sciezka.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None
        )
    else:
        # Tylko zapis zakłada plik. Odczyt niczego nie tworzy, więc brak pliku zostaje błędem SQLite.
        utworz_plik_wedlug_umaski(sciezka)
        conn = sqlite3.connect(sciezka, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def otworz_wylacznie(sciezka: Path) -> sqlite3.Connection:
    """Otwiera istniejący plik bez tworzenia i bez czekania: zajęta baza zgłasza `sqlite3.OperationalError` od razu."""
    # Tryb `rw` nie tworzy pliku, którego brak, więc literówka w ścieżce nie zakłada pustej bazy.
    return sqlite3.connect(f"{sciezka.resolve().as_uri()}?mode=rw", uri=True, timeout=0, isolation_level=None)


def czy_uszkodzenie(blad: sqlite3.DatabaseError) -> bool:
    """Czy błąd SQLite mówi, że plik bazy jest uszkodzony. Zajęta albo nieczytelna baza to inny błąd."""
    # Maska zdejmuje rozszerzenie kodu, np. SQLITE_CORRUPT_INDEX, bo dotyczy tej samej przyczyny.
    return blad.sqlite_errorcode & 0xFF in _KODY_USZKODZENIA


_KODY_USZKODZENIA = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


def migruj(conn: sqlite3.Connection, *, teraz: datetime) -> tuple[str, ...]:
    """Stosuje po kolei migracje, których jeszcze nie ma w bazie. Zwraca ich nazwy."""
    pliki = _pliki_migracji()
    zastosowane = _zastosowane(conn)
    _sprawdz_zgodnosc(zastosowane, pliki)
    nowe = tuple(m for m in pliki if m.numer not in zastosowane)
    if not nowe:
        return ()
    zastosowano = chwila_utc(teraz)
    for migracja in nowe:
        _zastosuj(conn, migracja, zastosowano)
    return tuple(m.nazwa for m in nowe)


def oczekujace_migracje(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Nazwy migracji, których baza jeszcze nie ma. Działa też na połączeniu tylko do odczytu."""
    pliki = _pliki_migracji()
    zastosowane = _zastosowane(conn)
    _sprawdz_zgodnosc(zastosowane, pliki)
    return tuple(m.nazwa for m in pliki if m.numer not in zastosowane)


def _tekst_wersji(wersja: tuple[int, ...]) -> str:
    return ".".join(str(czesc) for czesc in wersja)


def _pliki_migracji() -> tuple[_Migracja, ...]:
    pliki: list[_Migracja] = []
    for sciezka in MIGRACJE_DIR.glob("*.sql"):
        dopasowanie = _WZOR_NAZWY.fullmatch(sciezka.name)
        if dopasowanie is None:
            raise ValueError(f"Zła nazwa pliku migracji: {sciezka.name}")
        bajty = sciezka.read_bytes()
        pliki.append(
            _Migracja(
                numer=int(dopasowanie.group(1)),
                nazwa=sciezka.name,
                sha256=hashlib.sha256(bajty).hexdigest(),
                tresc=bajty.decode("utf-8"),
            )
        )
    numery = [m.numer for m in pliki]
    if len(set(numery)) != len(numery):
        raise ValueError("Dwa pliki migracji mają ten sam numer.")
    return tuple(sorted(pliki, key=lambda m: m.numer))


def _zastosowane(conn: sqlite3.Connection) -> dict[int, tuple[str, str]]:
    # Przed pierwszą migracją tabeli jeszcze nie ma, a połączenie tylko do odczytu nie może jej tworzyć.
    czy_jest = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schemat_migracja'"
    ).fetchone()
    if czy_jest is None:
        return {}
    wiersze: list[tuple[int, str, str]] = conn.execute(
        "SELECT numer, nazwa, sha256 FROM schemat_migracja"
    ).fetchall()
    return {numer: (nazwa, sha256) for numer, nazwa, sha256 in wiersze}


def _sprawdz_zgodnosc(
    zastosowane: dict[int, tuple[str, str]], pliki: tuple[_Migracja, ...]
) -> None:
    if not zastosowane:
        return
    najwyzsza_w_bazie = max(zastosowane)
    najwyzsza_w_programie = max((m.numer for m in pliki), default=0)
    if najwyzsza_w_bazie > najwyzsza_w_programie:
        raise Odmowa(
            kod="baza.nowsza_niz_program",
            komunikat="Baza pochodzi z nowszej wersji programu. Dane są całe.",
            co_dalej=(
                f"Zainstaluj wersję programu z migracją {najwyzsza_w_bazie:04d} albo nowszą."
            ),
        )
    znane = {m.numer: m for m in pliki}
    for numer, (nazwa, sha256) in zastosowane.items():
        migracja = znane.get(numer)
        if migracja is None or migracja.nazwa != nazwa or migracja.sha256 != sha256:
            raise Odmowa(
                kod="baza.migracja_zmieniona",
                komunikat=f"Wydany plik migracji {nazwa} został zmieniony albo go brak.",
                co_dalej="Przywróć plik migracji z wydania programu. Zmiany idą do nowej migracji.",
            )


def _zastosuj(conn: sqlite3.Connection, migracja: _Migracja, zastosowano: str) -> None:
    przebudowa = migracja.tresc.split("\n", 1)[0].strip() == PRZEBUDOWA
    if przebudowa:
        # Przebudowa usuwa starą tabelę razem z jej kluczami, więc klucze wracają dopiero po kontroli.
        conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            zdjete: dict[str, str] = _zdejmij_wyzwalacze(conn) if przebudowa else {}
            for polecenie in _zdania(migracja.tresc):
                conn.execute(polecenie)
            if przebudowa:
                _odtworz_wyzwalacze(conn, zdjete)
                if conn.execute("PRAGMA foreign_key_check").fetchall():
                    raise sqlite3.IntegrityError(
                        f"Migracja {migracja.nazwa} zostawia naruszone klucze obce."
                    )
            conn.execute(
                "INSERT INTO schemat_migracja (numer, nazwa, sha256, zastosowano) "
                "VALUES (?, ?, ?, ?)",
                (migracja.numer, migracja.nazwa, migracja.sha256, zastosowano),
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        if przebudowa:
            conn.execute("PRAGMA foreign_keys = ON")


def _zdania(tresc: str) -> Iterator[str]:
    """Dzieli plik na pojedyncze polecenia.

    `executescript` zatwierdza otwartą transakcję, a cały plik musi wejść w jedną transakcję
    razem z wpisem migracji, więc polecenia idą przez `execute`.
    """
    poczatek = 0
    for i, znak in enumerate(tresc):
        if znak == ";" and sqlite3.complete_statement(tresc[poczatek : i + 1]):
            yield tresc[poczatek : i + 1]
            poczatek = i + 1
    reszta = tresc[poczatek:]
    if any(linia.strip() and not linia.strip().startswith("--") for linia in reszta.splitlines()):
        raise ValueError("Plik migracji kończy się poleceniem bez średnika.")


def _cytuj(nazwa: str) -> str:
    return '"' + nazwa.replace('"', '""') + '"'


def _zdejmij_wyzwalacze(conn: sqlite3.Connection) -> dict[str, str]:
    wyzwalacze: dict[str, str] = dict(
        conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'").fetchall()
    )
    for nazwa in wyzwalacze:
        conn.execute(f"DROP TRIGGER {_cytuj(nazwa)}")
    return wyzwalacze


def _odtworz_wyzwalacze(conn: sqlite3.Connection, zdjete: dict[str, str]) -> None:
    # Wyzwalacz, który plik utworzył sam, zostaje taki, jaki go napisał.
    obecne = {
        nazwa for (nazwa,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
    }
    for nazwa, polecenie in zdjete.items():
        if nazwa not in obecne:
            conn.execute(polecenie)
