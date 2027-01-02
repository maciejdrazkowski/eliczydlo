"""SQL tabeli `odpad_roczny`. Tylko te funkcje czytają i zapisują tabelę."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_odpady import MasaOdpadu, ZapiszOdpad
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`: niebezpieczny i komunalny jako liczby 0 albo 1, masa jako tekst.
type _Surowy = tuple[str, int, int, str]

_KOLUMNY = "kod, niebezpieczny, komunalny, masa_kg"


def dodaj(conn: sqlite3.Connection, p: ZapiszOdpad, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO odpad_roczny (rok, kod, niebezpieczny, komunalny, masa_kg, utworzono) VALUES (?, ?, ?, ?, ?, ?)",
        (p.rok, p.kod, int(p.niebezpieczny), int(p.komunalny), str(p.masa_kg), chwila_utc(teraz)),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru wpisu odpadu.")
    return kursor.lastrowid


def wycofaj(conn: sqlite3.Connection, odpad_id: int, teraz: datetime) -> None:
    kursor = conn.execute(
        "UPDATE odpad_roczny SET wycofano = ? WHERE id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), odpad_id),
    )
    if kursor.rowcount != 1:
        raise RuntimeError(f"Wpisu odpadu {odpad_id} nie wycofano, bo nie jest czynny.")


def wczytaj_czynny(conn: sqlite3.Connection, odpad_id: int) -> MasaOdpadu | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM odpad_roczny WHERE id = ? AND wycofano IS NULL",
        (odpad_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def czynny_kod(conn: sqlite3.Connection, rok: int, kod: str) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM odpad_roczny WHERE rok = ? AND kod = ? AND wycofano IS NULL",
        (rok, kod),
    ).fetchone()
    return wiersz is not None


def czynne(conn: sqlite3.Connection, rok: int) -> tuple[MasaOdpadu, ...]:
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM odpad_roczny WHERE rok = ? AND wycofano IS NULL ORDER BY kod, id",
        (rok,),
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def lata_z_czynnymi(conn: sqlite3.Connection, od_roku: int) -> tuple[int, ...]:
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT DISTINCT rok FROM odpad_roczny WHERE rok >= ? AND wycofano IS NULL ORDER BY rok",
        (od_roku,),
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def _wiersz(wiersz: _Surowy) -> MasaOdpadu:
    kod, niebezpieczny, komunalny, masa_kg = wiersz
    return MasaOdpadu(
        kod=kod,
        niebezpieczny=bool(niebezpieczny),
        komunalny=bool(komunalny),
        masa_kg=Decimal(masa_kg),
    )
