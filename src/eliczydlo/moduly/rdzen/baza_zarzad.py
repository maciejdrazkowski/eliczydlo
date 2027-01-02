"""SQL członków zarządu: wiersze `czlonek_zarzadu`. Funkcje nie otwierają transakcji i nie piszą do dziennika."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.rdzen.dane_zarzad import KoniecMandatu, WierszCzlonka, ZapiszCzlonka
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.zapis import dodaj_zapis

_KOLUMNY = (
    "z.id, z.imie, z.nazwisko, z.funkcja, z.osoba_id, z.powolano, z.kadencja_lat, z.umowa_do, "
    "z.ostatni_rok_do, z.wspolna_od, z.koniec, z.powod_konca"
)

type _Wiersz = tuple[
    int, str, str, str, int | None, str, int | None, str | None, str | None, str | None, str | None, str | None
]


def wstaw(conn: sqlite3.Connection, teraz: datetime, p: ZapiszCzlonka) -> int:
    return dodaj_zapis(
        conn,
        "czlonek_zarzadu",
        {
            "imie": p.imie,
            "nazwisko": p.nazwisko,
            "funkcja": p.funkcja,
            "osoba_id": p.osoba_id,
            "powolano": p.powolano.isoformat(),
            "kadencja_lat": p.kadencja_lat,
            "umowa_do": _dzien(p.umowa_do),
            "ostatni_rok_do": _dzien(p.ostatni_rok_do),
            "wspolna_od": _dzien(p.wspolna_od),
        },
        teraz=teraz,
    )


def czynni(conn: sqlite3.Connection) -> tuple[WierszCzlonka, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM czlonek_zarzadu AS z WHERE z.wycofano IS NULL ORDER BY z.powolano, z.id",
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def czynny(conn: sqlite3.Connection, zarzad_id: int) -> WierszCzlonka | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM czlonek_zarzadu AS z WHERE z.id = ? AND z.wycofano IS NULL",
        (zarzad_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def zakoncz(conn: sqlite3.Connection, zarzad_id: int, dzien: date, powod: KoniecMandatu) -> None:
    conn.execute(
        "UPDATE czlonek_zarzadu SET koniec = ?, powod_konca = ? WHERE id = ?",
        (dzien.isoformat(), powod.value, zarzad_id),
    )


def wycofaj(conn: sqlite3.Connection, teraz: datetime, zarzad_id: int) -> None:
    conn.execute(
        "UPDATE czlonek_zarzadu SET wycofano = ? WHERE id = ?",
        (chwila_utc(teraz), zarzad_id),
    )


def _dzien(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _wiersz(wiersz: _Wiersz) -> WierszCzlonka:
    (
        zarzad_id,
        imie,
        nazwisko,
        funkcja,
        osoba_id,
        powolano,
        kadencja_lat,
        umowa_do,
        ostatni_rok_do,
        wspolna_od,
        koniec,
        powod_konca,
    ) = wiersz
    return WierszCzlonka(
        id=zarzad_id,
        imie=imie,
        nazwisko=nazwisko,
        funkcja=funkcja,
        osoba_id=osoba_id,
        powolano=date.fromisoformat(powolano),
        kadencja_lat=kadencja_lat,
        umowa_do=_data(umowa_do),
        ostatni_rok_do=_data(ostatni_rok_do),
        wspolna_od=_data(wspolna_od),
        koniec=_data(koniec),
        powod_konca=None if powod_konca is None else KoniecMandatu(powod_konca),
    )


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)
