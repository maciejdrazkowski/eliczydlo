"""Tabela `okres_obrotowy`: odczyt i zapis wierszy roku obrotowego. Reguł i odmów tu nie ma."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, PodstawaZamkniecia, RodzajOkresu
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[int, str, str, str, str | None, str | None, str | None]

_KOLUMNY = 'id, nazwa, od, "do", rodzaj, przyjety_od, podstawa_zamkniecia'


@dataclass(frozen=True, slots=True)
class WierszOkresu:
    id: int
    nazwa: str
    od: date
    do: date
    # None to rok przeniesiony, którego rodzaju nie zapisano.
    rodzaj: RodzajOkresu | None
    przyjety_od: date | None
    podstawa_zamkniecia: PodstawaZamkniecia | None


def dodaj(conn: sqlite3.Connection, p: OtworzOkres, teraz: datetime) -> int:
    kursor = conn.execute(
        'INSERT INTO okres_obrotowy (nazwa, od, "do", rodzaj, przyjety_od, podstawa_zamkniecia, utworzono) '
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            p.nazwa,
            p.od.isoformat(),
            p.do.isoformat(),
            p.rodzaj.name,
            _iso(p.przyjety_od),
            None if p.podstawa_zamkniecia is None else p.podstawa_zamkniecia.name,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def zakoncz(conn: sqlite3.Connection, okres_id: int, do: date, podstawa: PodstawaZamkniecia) -> None:
    conn.execute(
        'UPDATE okres_obrotowy SET "do" = ?, rodzaj = ?, podstawa_zamkniecia = ? WHERE id = ?',
        (do.isoformat(), RodzajOkresu.KONIEC_KSIAG.name, podstawa.name, okres_id),
    )


def usun(conn: sqlite3.Connection, okres_id: int) -> None:
    conn.execute("DELETE FROM okres_obrotowy WHERE id = ?", (okres_id,))


def wczytaj(conn: sqlite3.Connection, okres_id: int) -> WierszOkresu | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM okres_obrotowy WHERE id = ?", (okres_id,)
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def lista(conn: sqlite3.Connection) -> tuple[WierszOkresu, ...]:
    wiersze: list[_Surowy] = conn.execute(f"SELECT {_KOLUMNY} FROM okres_obrotowy ORDER BY od").fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def na_dzien(conn: sqlite3.Connection, dzien: date) -> WierszOkresu | None:
    wiersz: _Surowy | None = conn.execute(
        f'SELECT {_KOLUMNY} FROM okres_obrotowy WHERE od <= ? AND "do" >= ? ORDER BY od LIMIT 1',
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def dekrety_po(conn: sqlite3.Connection, okres_id: int, dzien: date) -> int:
    # Liczy dekrety bez storna, których dzień ujecia jest od `dzien`. Dekret razem ze swoim stornem się nie liczy.
    wiersz: tuple[int] = conn.execute(
        "SELECT COUNT(*) FROM dekret AS d WHERE d.okres_obrotowy_id = ? AND d.data_ujecia >= ? "
        "AND d.rodzaj_zapisu <> 'storno' "
        "AND NOT EXISTS (SELECT 1 FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno')",
        (okres_id, dzien.isoformat()),
    ).fetchone()
    return int(wiersz[0])


def _wiersz(wiersz: _Surowy) -> WierszOkresu:
    id_, nazwa, od, do, rodzaj, przyjety_od, podstawa = wiersz
    return WierszOkresu(
        id=id_,
        nazwa=nazwa,
        od=date.fromisoformat(od),
        do=date.fromisoformat(do),
        rodzaj=None if rodzaj is None else RodzajOkresu[rodzaj],
        przyjety_od=None if przyjety_od is None else date.fromisoformat(przyjety_od),
        podstawa_zamkniecia=None if podstawa is None else PodstawaZamkniecia[podstawa],
    )


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()
