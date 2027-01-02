"""Tabela `konto`: odczyt i zapis wierszy planu kont. Reguł i odmów tu nie ma."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu, RodzajKonta, TypSalda
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[int, str, str, str, str, int, int]

_KOLUMNY = "id, numer, nazwa, rodzaj, typ_salda, w_dniu, wycofano IS NOT NULL"


def dodaj(
    conn: sqlite3.Connection,
    numer: str,
    nazwa: str,
    rodzaj: RodzajKonta,
    typ_salda: TypSalda,
    nadrzedne_id: int | None,
    w_dniu: bool,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO konto (numer, nazwa, rodzaj, typ_salda, nadrzedne_id, w_dniu, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (numer, nazwa, rodzaj.name, typ_salda.name, nadrzedne_id, int(w_dniu), chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


def zmien(conn: sqlite3.Connection, konto_id: int, nazwa: str, w_dniu: bool) -> None:
    conn.execute("UPDATE konto SET nazwa = ?, w_dniu = ? WHERE id = ?", (nazwa, int(w_dniu), konto_id))


def zmien_w_dniu_analityki(conn: sqlite3.Connection, nadrzedne_id: int, w_dniu: bool) -> None:
    conn.execute("UPDATE konto SET w_dniu = ? WHERE nadrzedne_id = ?", (int(w_dniu), nadrzedne_id))


def wczytaj(conn: sqlite3.Connection, konto_id: int) -> KontoPlanu | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM konto WHERE id = ?", (konto_id,)
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def po_numerze(conn: sqlite3.Connection, numer: str) -> KontoPlanu | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM konto WHERE numer = ?", (numer,)
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def lista(conn: sqlite3.Connection) -> tuple[KontoPlanu, ...]:
    wiersze: list[_Surowy] = conn.execute(f"SELECT {_KOLUMNY} FROM konto ORDER BY numer").fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def liczba(conn: sqlite3.Connection) -> int:
    wynik: tuple[int] = conn.execute("SELECT COUNT(*) FROM konto").fetchone()
    return int(wynik[0])


def _wiersz(wiersz: _Surowy) -> KontoPlanu:
    id_, numer, nazwa, rodzaj, typ_salda, w_dniu, wycofane = wiersz
    return KontoPlanu(
        id=id_,
        numer=numer,
        nazwa=nazwa,
        rodzaj=RodzajKonta[rodzaj],
        typ_salda=TypSalda[typ_salda],
        w_dniu=bool(w_dniu),
        wycofane=bool(wycofane),
    )
