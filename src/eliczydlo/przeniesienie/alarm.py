"""Alarm po zmianie starego pliku, który firma już przeszła.

Osobno zainstalowany stary program może dopisać wpis do starej bazy. Taki wpis zwykle leży
w `-wal`, więc sam rozmiar pliku głównego nie wystarcza. Zmianę pokazuje rozmiar i czas starego
pliku oraz `-wal` zapisane w znaczniku. Skróty tabel liczy się dopiero przy różnicy.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from eliczydlo.przeniesienie.dowod import skrot_tabeli
from eliczydlo.przeniesienie.zrodlo import schemat
from eliczydlo.silnik import baza
from eliczydlo.stan_firmy import sciezka_znacznika


class BladStarejBazy(Exception):
    """Stara baza nie dała się odczytać przez SQLite. Flagi mówią, jak to opisać na stronie, bez detali SQLite."""

    def __init__(self, *, zajeta: bool, uszkodzona: bool) -> None:
        super().__init__("stara baza nie dała się odczytać")
        self.zajeta = zajeta
        self.uszkodzona = uszkodzona


def zmienione_tabele(conn: sqlite3.Connection, stara: Path) -> tuple[str, ...]:
    """Tabele starej bazy różniące się od skrótów zapisanych przy przełączeniu.

    `conn` to połączenie z nowym plikiem, w którym leży `przeniesienie_ksiag`. Pusty wynik
    znaczy, że stara baza nie zmieniła się od przełączenia albo że jej plik już nie istnieje:
    firma założona w nowym programie nie ma starego pliku i nie ma czego porównywać.
    """
    try:
        return _zmienione_tabele(conn, stara)
    except sqlite3.Error as blad:
        # Zajęta baza zgłasza BUSY albo LOCKED. Maska zdejmuje rozszerzenie kodu, tak jak w `czy_uszkodzenie`
        zajeta = getattr(blad, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        uszkodzona = isinstance(blad, sqlite3.DatabaseError) and baza.czy_uszkodzenie(blad)
        raise BladStarejBazy(zajeta=zajeta, uszkodzona=uszkodzona) from blad


def _zmienione_tabele(conn: sqlite3.Connection, stara: Path) -> tuple[str, ...]:
    wiersz = conn.execute(
        "SELECT stare_skroty_json FROM przeniesienie_ksiag ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if wiersz is None:
        return ()
    zapisane: dict[str, str] = json.loads(wiersz[0])
    if not stara.is_file() or not _zmieniony_plik(stara):
        return ()
    with closing(baza.otworz(stara, tylko_odczyt=True)) as biezaca:
        biezace = skroty_starej(biezaca)
    return tuple(sorted(t for t in zapisane.keys() | biezace.keys() if zapisane.get(t) != biezace.get(t)))


def skroty_starej(conn: sqlite3.Connection) -> dict[str, str]:
    """SHA-256 każdej tabeli starej bazy. Tabela migracji nie ma losu, więc nie wchodzi do skrótów."""
    return {tabela: skrot_tabeli(conn, tabela) for tabela in sorted({k.tabela for k in schemat(conn).kolumny})}


def rozmiar_i_zmiana(plik: Path) -> tuple[int | None, int | None]:
    """Rozmiar i czas zmiany pliku w nanosekundach, a `None` dla brakującego pliku."""
    try:
        stat = plik.stat()
    except FileNotFoundError:
        return None, None
    return stat.st_size, stat.st_mtime_ns


def plik_wal(stara: Path) -> Path:
    return stara.with_name(stara.name + "-wal")


def _zmieniony_plik(stara: Path) -> bool:
    try:
        dane: object = json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        # Brak albo zepsuty znacznik nie pozwala porównać rozmiarów, więc sprawdza się skróty.
        return True
    if not isinstance(dane, dict):
        return True
    rozmiar, zmiana = rozmiar_i_zmiana(stara)
    wal_rozmiar, wal_zmiana = rozmiar_i_zmiana(plik_wal(stara))
    zapisane = (
        dane.get("stary_rozmiar"),
        dane.get("stary_zmieniono_ns"),
        dane.get("wal_rozmiar"),
        dane.get("wal_zmieniono_ns"),
    )
    return zapisane != (rozmiar, zmiana, wal_rozmiar, wal_zmiana)
