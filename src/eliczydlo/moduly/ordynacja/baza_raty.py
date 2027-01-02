"""SQL wpłat na raty: czynne wpłaty po rozliczeniu storn i poprawek, zapisy wpłat, uzupełnienie decyzji i odczyt wniosku. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_raty import WplataRaty
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

TABELA_WPLAT = "decyzja_organu_wplata"

# Wpłata jest czynna, gdy sama nie jest stornem i żadne storno na nią nie wskazuje. Poprawka zastępuje wpłatę, którą koryguje.
_CZYNNE = (
    "w.rodzaj_zapisu <> 'storno' AND NOT EXISTS "
    "(SELECT 1 FROM decyzja_organu_wplata s WHERE s.koryguje_id = w.id AND s.rodzaj_zapisu = 'storno')"
)
_KOLUMNY = "w.id, w.rata_id, w.data, w.kwota_gr"

type _Wiersz = tuple[int, int, str, int]


def wplaty_czynne(conn: sqlite3.Connection, rata_id: int) -> tuple[WplataRaty, ...]:
    # Kolejność po dniu i numerze decyduje, która wpłata dopełniła ratę.
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM {TABELA_WPLAT} w WHERE w.rata_id = ? AND {_CZYNNE} ORDER BY w.data, w.id",
        (rata_id,),
    ).fetchall()
    return tuple(_wplata(wiersz) for wiersz in wiersze)


def wczytaj_wplate_czynna(conn: sqlite3.Connection, wplata_id: int) -> WplataRaty | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {TABELA_WPLAT} w WHERE w.id = ? AND {_CZYNNE}", (wplata_id,)
    ).fetchone()
    return None if wiersz is None else _wplata(wiersz)


def wplaty_rejestru_dnia(
    conn: sqlite3.Connection, data: date, okres: str, osoba_id: int | None
) -> tuple[tuple[str, Decimal], ...]:
    # Storno kopiuje datę, okres i osobę oryginału, więc suma tych wierszy to czynne wpłaty rejestru.
    wiersze: list[tuple[str, int]] = conn.execute(
        "SELECT rodzaj, kwota_gr FROM wplata WHERE data = ? AND okres = ? AND COALESCE(osoba_id, 0) = COALESCE(?, 0)",
        (data.isoformat(), okres, osoba_id),
    ).fetchall()
    return tuple((rodzaj, z_groszy(kwota_gr)) for rodzaj, kwota_gr in wiersze)


def dodaj_wplate(conn: sqlite3.Connection, rata_id: int, data: date, kwota: Decimal, teraz: datetime) -> int:
    return zapis.dodaj_zapis(
        conn,
        TABELA_WPLAT,
        {
            "rata_id": rata_id,
            "data": data.isoformat(),
            "kwota_gr": na_grosze(kwota),
            "rodzaj_zapisu": "pierwotny",
            "koryguje_id": None,
            "powod_korekty": None,
        },
        teraz=teraz,
    )


def storno_wplaty(conn: sqlite3.Connection, wplata_id: int, powod: str, teraz: datetime) -> int:
    # Storno kopiuje wpłatę z datą i rata z ujemną kwotą, więc suma czynnych wpłat spada o jej kwotę.
    return zapis.stornuj(conn, TABELA_WPLAT, wplata_id, naglowek={}, powod=powod, teraz=teraz)


def poprawka_wplaty(
    conn: sqlite3.Connection,
    wplata_id: int,
    rata_id: int,
    data: date,
    kwota: Decimal,
    powod: str,
    teraz: datetime,
) -> int:
    return zapis.dodaj_zapis(
        conn,
        TABELA_WPLAT,
        {
            "rata_id": rata_id,
            "data": data.isoformat(),
            "kwota_gr": na_grosze(kwota),
            "rodzaj_zapisu": "poprawka",
            "koryguje_id": wplata_id,
            "powod_korekty": powod,
        },
        teraz=teraz,
    )


def uzupelnij_termin_pierwotny(conn: sqlite3.Connection, decyzja_id: int, termin: date) -> None:
    # Termin wpisuje się tylko tam, gdzie go nie ma, więc zapytanie nie nadpisuje wpisanej wartości.
    kursor = conn.execute(
        "UPDATE decyzja_organu SET termin_pierwotny = ? WHERE id = ? AND termin_pierwotny IS NULL",
        (termin.isoformat(), decyzja_id),
    )
    if kursor.rowcount != 1:
        raise ValueError(f"Decyzja {decyzja_id} ma już pierwotny termin albo nie istnieje.")


def uzupelnij_odsetki_raty(conn: sqlite3.Connection, rata_id: int, w_tym_odsetki: Decimal) -> None:
    zapis.dopnij(conn, "rata", rata_id, {"w_tym_odsetki_gr": na_grosze(w_tym_odsetki)})


def wniosek_decyzji(conn: sqlite3.Connection, decyzja_id: int) -> date | None:
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT wniosek FROM decyzja_organu WHERE id = ?", (decyzja_id,)
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return date.fromisoformat(wiersz[0])


def _wplata(wiersz: _Wiersz) -> WplataRaty:
    id_, rata_id, data, kwota_gr = wiersz
    return WplataRaty(id=id_, rata_id=rata_id, data=date.fromisoformat(data), kwota=z_groszy(kwota_gr))
