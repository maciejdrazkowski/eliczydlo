"""Kopia ksiąg i odtworzenie nowej bazy z kopii.

Kopia powstaje przy otwartym połączeniu, więc zawiera zatwierdzony stan całej bazy.
Odtworzenie nie czyta starego pliku. Pracuje tylko na kopii i na nowej bazie.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.stan_firmy import sciezka_nowej

if TYPE_CHECKING:
    from eliczydlo.silnik.zegar import Zegar

PREFIKS_KOPII = "ksiegi-kopia-"
# Katalog kopii ksiąg obok pliku firmy. Odtworzenie i kopia przed migracją czytają i piszą tylko tutaj.
KATALOG_KOPII = "kopie-ksiag"
PREFIKS_USZKODZONEJ = "eliczydlo.ksiegi-uszkodzona-"
# Plik roboczy kopii ma inną nazwę, więc przerwany zapis nie wygląda jak gotowa kopia.
ROBOCZA_KOPII = ".robocza-a"
# Plik roboczy nie ma końcówki .sqlite, więc stan firmy go nie widzi do zmiany nazwy.
ROBOCZA_NOWEJ = ".robocza"
# Drugi rodzaj pliku roboczego, sprzątany tak samo jak pierwszy.
ROBOCZA_B = ".robocza-b"
KONCOWKI_ROBOCZYCH = (ROBOCZA_KOPII, ROBOCZA_B)
# Plik roboczy młodszy niż doba może być jeszcze zapisywany, więc zostaje.
WIEK_ROBOCZEGO = timedelta(hours=24)
KLUCZ_NUMERACJI = "faktury.numeracja_do_potwierdzenia"
# Dwukropek zabroniony w nazwach plików na Windows, więc czas zapisuje się z myślnikami.
_FORMAT_ZNACZNIKA = "%Y-%m-%dT%H-%M-%S-%fZ"
_NAZWA_KOPII = re.compile(
    re.escape(PREFIKS_KOPII) + r"(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{6}Z)\.sqlite"
)


@dataclass(frozen=True, slots=True)
class Kopia:
    """Plik kopii w katalogu kopii. Czas jest z nazwy pliku, bo listy nie czyta treści."""

    nazwa: str
    plik: Path
    utworzono: datetime


def zrob_kopie(conn: sqlite3.Connection, katalog: Path, zegar: Zegar) -> Path:
    """Zapisuje całą bazę do nowego pliku kopii i zwraca jego ścieżkę.

    Kopia najpierw powstaje jako plik roboczy, który po sprawdzeniu dostaje nazwę kopii.
    Nieudana kopia nie zostawia pliku pod nazwą kopii.
    """
    katalog.mkdir(parents=True, exist_ok=True)
    plik = _wolna_sciezka(katalog, PREFIKS_KOPII, zegar.teraz())
    robocza = plik.with_name(plik.name + ROBOCZA_KOPII)
    robocza.unlink(missing_ok=True)
    try:
        conn.execute("VACUUM INTO ?", (str(robocza),))
        sprawdz_kopie(robocza)
        os.replace(robocza, plik)
    except BaseException:
        robocza.unlink(missing_ok=True)
        raise
    return plik


def sprawdz_kopie(plik: Path) -> None:
    """Odmawia, gdy plik nie otwiera się jako baza albo nie przechodzi `PRAGMA integrity_check`.

    Plik otwiera tylko do odczytu, więc sprawdzenie go nie zmienia.
    """
    wynik: list[tuple[str]] = []
    try:
        with closing(otworz(plik, tylko_odczyt=True)) as conn:
            # Czytamy wszystkie wiersze, bo uszkodzenie zwykle zgłasza dopiero drugi wiersz.
            wynik = conn.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError:
        # Brak pliku, zły nagłówek i uszkodzone strony kończą się tym samym błędem.
        wynik = []
    if wynik != [("ok",)]:
        raise Odmowa(
            kod="baza.kopia_uszkodzona",
            komunikat=f"Kopia {plik.name} nie przechodzi sprawdzenia spójności.",
            co_dalej="Wybierz inną kopię. Bieżące księgi się nie zmieniły.",
        )


def kopia_dzienna(plik_nowej: Path, katalog: Path, zegar: Zegar) -> Path | None:
    """Kopia ksiąg raz dziennie przy starcie. Gdy dziś (czas warszawski) jest już kopia, nic nie robi i zwraca `None`.

    Inaczej otwiera nową bazę i robi kopię przy otwartym połączeniu. Błąd idzie wołającemu, bo start nie może
    po cichu ominąć kopii.
    """
    dzis = zegar.dzis()
    if any(kopia.utworzono.astimezone(WARSZAWA).date() == dzis for kopia in kopie(katalog)):
        return None
    with closing(otworz(plik_nowej)) as conn:
        return zrob_kopie(conn, katalog, zegar)


def kopie(katalog: Path) -> tuple[Kopia, ...]:
    """Kopie z katalogu, od najstarszej. Pliki obce i pliki robocze są pomijane."""
    if not katalog.is_dir():
        return ()
    wynik: list[Kopia] = []
    for plik in katalog.iterdir():
        dopasowanie = _NAZWA_KOPII.fullmatch(plik.name)
        if dopasowanie is None or not plik.is_file():
            continue
        utworzono = datetime.strptime(dopasowanie.group(1), _FORMAT_ZNACZNIKA).replace(tzinfo=UTC)
        wynik.append(Kopia(nazwa=plik.name, plik=plik, utworzono=utworzono))
    return tuple(sorted(wynik, key=lambda k: (k.utworzono, k.nazwa)))


def ostatni_wpis(plik: Path) -> datetime | None:
    """Chwila najnowszego wpisu w kopii, czytana tylko do odczytu. `None`, gdy nie ma żadnego.

    Wpisem jest wiersz z kolumną `utworzono`, którą zapis wypełnia przez `chwila_utc`. Format
    jest jednakowy, więc największy tekst to najnowsza chwila.
    """
    najnowszy: str | None = None
    with closing(otworz(plik, tylko_odczyt=True)) as conn:
        tabele: list[tuple[str]] = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (tabela,) in tabele:
            kolumny: list[tuple[object, ...]] = conn.execute(
                f'PRAGMA table_info("{tabela}")'
            ).fetchall()
            if not any(kolumna[1] == "utworzono" for kolumna in kolumny):
                continue
            (wartosc,) = conn.execute(
                f'SELECT MAX(utworzono) FROM "{tabela}"'
            ).fetchone()
            if isinstance(wartosc, str) and (najnowszy is None or wartosc > najnowszy):
                najnowszy = wartosc
    if najnowszy is None:
        return None
    return datetime.fromisoformat(najnowszy).astimezone(UTC)


def odtworz_kopie(stara: Path, kopia: Path, zegar: Zegar) -> None:
    """Zakłada nową bazę z kopii. Działa, gdy nowej bazy nie ma albo jest uszkodzona.

    Najpierw sprawdza kopię, więc odmowa przy złej kopii nic nie zmienia. Uszkodzona nowa baza
    zostaje obok pod nową nazwą. Zmiana nazwy jest ostatnim krokiem: przerwanie wcześniej
    zostawia firmę bez nowej bazy, a stara baza nie jest dotykana.
    """
    sprawdz_kopie(kopia)
    nowa = sciezka_nowej(stara)
    if nowa.exists():
        try:
            sprawdz_kopie(nowa)
        except Odmowa:
            # Uszkodzony plik nie jest kasowany, bo może mieć dane, których kopia nie ma.
            os.replace(nowa, _wolna_sciezka(nowa.parent, PREFIKS_USZKODZONEJ, zegar.teraz()))
        else:
            raise Odmowa(
                kod="baza.nowa_baza_sprawna",
                komunikat=f"Nowa baza {nowa.name} jest sprawna, więc kopia jej nie zastąpi.",
                co_dalej="Odtworzenie działa tylko przy braku albo uszkodzeniu nowej bazy.",
            )
    robocza = nowa.with_suffix(ROBOCZA_NOWEJ)
    try:
        shutil.copyfile(kopia, robocza)
        sprawdz_kopie(robocza)
        # Po kopii mogły powstać faktury, których w niej nie ma, więc numeru nie wolno wydać
        # do potwierdzenia. Okno zaczyna się dziś, a wcześniejszy zapis dostaje koniec wczoraj.
        with closing(otworz(robocza)) as conn, transakcja(conn):
            zmien_od(
                conn,
                "ustawienie",
                od=zegar.dzis(),
                wartosci={"wartosc": "tak"},
                klucz={"klucz": KLUCZ_NUMERACJI},
                teraz=zegar.teraz(),
            )
        os.replace(robocza, nowa)
    except BaseException:
        robocza.unlink(missing_ok=True)
        raise


def sprzatnij_robocze(katalog: Path, zegar: Zegar) -> tuple[str, ...]:
    """Kasuje pliki robocze kopii starsze niż doba i zwraca ich nazwy.

    Plik roboczy powstaje w katalogu kopii i po sprawdzeniu zmienia nazwę. Starszy ślad to przerwany
    zapis, który nikt nie dokończy, więc można go usunąć bez utraty kopii.
    """
    if not katalog.is_dir():
        return ()
    granica = zegar.teraz() - WIEK_ROBOCZEGO
    skasowane: list[str] = []
    for plik in sorted(katalog.iterdir()):
        if not plik.name.endswith(KONCOWKI_ROBOCZYCH) or not plik.is_file():
            continue
        zmieniono = datetime.fromtimestamp(plik.stat().st_mtime, UTC)
        if zmieniono < granica:
            plik.unlink()
            skasowane.append(plik.name)
    return tuple(skasowane)


def _znacznik(chwila: datetime) -> str:
    return chwila.astimezone(UTC).strftime(_FORMAT_ZNACZNIKA)


def _wolna_sciezka(katalog: Path, prefiks: str, chwila: datetime) -> Path:
    # Ta sama chwila daje tę samą nazwę. Zamiast nadpisać istniejący plik, przesuwa znacznik
    # o mikrosekundę, bo nadpisanie kopii albo uszkodzonej bazy kasuje dane.
    while True:
        plik = katalog / f"{prefiks}{_znacznik(chwila)}.sqlite"
        if not plik.exists():
            return plik
        chwila += timedelta(microseconds=1)
