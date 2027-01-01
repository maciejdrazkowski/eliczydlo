"""Zapis pliku: wiersz w tabeli `plik` w transakcji usługi, a plik na dysku po jej zatwierdzeniu.

Błąd dysku nie cofa wpisu w księdze. Treść trafia wtedy do `plik_oczekujacy`, skąd da się ją
zapisać ponownie.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import po_zatwierdzeniu, transakcja, wymagaj_aktywnej


@dataclass(frozen=True, slots=True)
class ZapisanyPlik:
    id: int
    klucz: str


def zapisz_plik(
    conn: sqlite3.Connection,
    plik: Plik,
    katalog: Path,
    *,
    id_polecenia: str,
    teraz: datetime,
) -> ZapisanyPlik:
    wymagaj_aktywnej(conn, "zapisz_plik")
    sha256 = hashlib.sha256(plik.tresc).hexdigest()
    istniejacy: tuple[int, str] | None = conn.execute(
        "SELECT id, klucz FROM plik WHERE sha256 = ?", (sha256,)
    ).fetchone()
    if istniejacy is not None:
        # Ta sama treść to ten sam plik, więc drugi zapis oddaje wiersz z pierwszego.
        return ZapisanyPlik(id=istniejacy[0], klucz=istniejacy[1])
    klucz = secrets.token_hex(16)
    sciezka = katalog / klucz
    utworzono = chwila_utc(teraz)
    kursor = conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (klucz, plik.nazwa, plik.typ_mime, str(sciezka), sha256, len(plik.tresc), utworzono),
    )
    plik_id = kursor.lastrowid
    if plik_id is None:
        raise RuntimeError("SQLite nie zwrócił numeru zapisanego pliku.")
    # Treść czeka w bazie od razu, w tej samej transakcji co wpis, więc przerwanie między zatwierdzeniem a zapisem na dysku nie gubi pliku.
    oczekujacy_id = _zapisz_oczekujacy(conn, id_polecenia, sciezka, plik.tresc, utworzono)
    # Dysk idzie dopiero po zatwierdzeniu, żeby zapis pliku nie wycofywał księgi.
    po_zatwierdzeniu(
        conn,
        lambda: _zapisz_na_dysku(conn, plik.tresc, sciezka, oczekujacy_id),
    )
    return ZapisanyPlik(id=plik_id, klucz=klucz)


def pliki_oczekujace(conn: sqlite3.Connection, id_polecenia: str) -> tuple[str, ...]:
    wiersze: list[tuple[str]] = conn.execute(
        "SELECT po.sciezka FROM plik_oczekujacy po "
        "JOIN dziennik_zdarzen dz ON dz.id = po.dziennik_id "
        "WHERE dz.id_polecenia = ? ORDER BY po.id",
        (id_polecenia,),
    ).fetchall()
    return tuple(sciezka for (sciezka,) in wiersze)


def plik_po_kluczu(conn: sqlite3.Connection, klucz: str) -> tuple[str, str, str | None] | None:
    """Nazwa, typ MIME i ścieżka pliku o tym kluczu albo `None`, gdy firma go nie ma."""
    wiersz: tuple[str, str, str | None] | None = conn.execute(
        "SELECT nazwa, typ_mime, sciezka FROM plik WHERE klucz = ?", (klucz,)
    ).fetchone()
    return wiersz


def _zapisz_oczekujacy(
    conn: sqlite3.Connection, id_polecenia: str, sciezka: Path, tresc: bytes, utworzono: str
) -> int:
    kursor = conn.execute(
        "INSERT INTO plik_oczekujacy (dziennik_id, sciezka, bajty, utworzono) VALUES (?, ?, ?, ?)",
        (_ostatni_wpis(conn, id_polecenia), str(sciezka), tresc, utworzono),
    )
    oczekujacy_id = kursor.lastrowid
    if oczekujacy_id is None:
        raise RuntimeError("SQLite nie zwrócił numeru oczekującego pliku.")
    return oczekujacy_id


def _zapisz_na_dysku(conn: sqlite3.Connection, tresc: bytes, sciezka: Path, oczekujacy_id: int) -> None:
    try:
        _zapisz(tresc, sciezka)
    except OSError:
        # Wiersz czeka w `plik_oczekujacy`, bo jego zapis w tej samej transakcji już przeszedł.
        return
    try:
        with transakcja(conn):
            conn.execute("DELETE FROM plik_oczekujacy WHERE id = ?", (oczekujacy_id,))
    except sqlite3.Error:
        # Zapis na dysku się udał, a wiersz został. Ponowny zapis napisze ten sam plik i wtedy go usunie.
        # Wyjątek tutaj poszedłby po zatwierdzonej księdze, więc przerwałby polecenie, które już się dokonało.
        return


def _zapisz(tresc: bytes, sciezka: Path) -> None:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    roboczy = sciezka.with_name(sciezka.name + ".tmp")
    # Plik roboczy i zmiana nazwy sprawiają, że czytający nigdy nie widzi połowy pliku.
    try:
        roboczy.write_bytes(tresc)
        roboczy.replace(sciezka)
    except OSError:
        # Przy pełnym dysku zostaje urwany plik roboczy, którego nikt nie czyta, więc usuwamy go od razu
        roboczy.unlink(missing_ok=True)
        raise


def _ostatni_wpis(conn: sqlite3.Connection, id_polecenia: str) -> int:
    wiersz: tuple[int | None] = conn.execute(
        "SELECT MAX(id) FROM dziennik_zdarzen WHERE id_polecenia = ?", (id_polecenia,)
    ).fetchone()
    if wiersz[0] is None:
        # Plik bez wpisu w księdze to błąd programu. Każdy zapis ma wpis w tej samej transakcji.
        raise ValueError(f"Brak wpisu dziennika dla polecenia {id_polecenia}.")
    return wiersz[0]
