"""SQL zgłoszeń wspólnika do ZUS: wiersze okresu ze złożeniem albo z samym plikiem. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.okres import Okres

# Złożenie czynne i nieodrzucone: nie jest cofnięte i urząd go nie odrzucił. Przygotowany plik złożenia nie ma.
_CZYNNE = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zlozenie c WHERE c.cofa_id = z.id) AND z.status <> 'odrzucone'"


def zlozone(conn: sqlite3.Connection, okres_wspolnika_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM okres_wspolnika_zgloszenie w JOIN zlozenie z ON z.id = w.zlozenie_id "
        f"WHERE w.okres_wspolnika_id = ? AND {_CZYNNE} LIMIT 1",
        (okres_wspolnika_id,),
    ).fetchone()
    return wiersz is not None


def zlozono_rodzaj(conn: sqlite3.Connection, okres_wspolnika_id: int, rodzaj: str) -> date | None:
    wiersz: tuple[str] | None = conn.execute(
        "SELECT w.zlozono FROM okres_wspolnika_zgloszenie w JOIN zlozenie z ON z.id = w.zlozenie_id "
        f"WHERE w.okres_wspolnika_id = ? AND w.rodzaj = ? AND {_CZYNNE} ORDER BY w.id DESC LIMIT 1",
        (okres_wspolnika_id, rodzaj),
    ).fetchone()
    return None if wiersz is None else date.fromisoformat(wiersz[0])


def przeniesiony_wiersz(conn: sqlite3.Connection, okres_wspolnika_id: int, rodzaj: str) -> int | None:
    # Wiersz bez złożenia to przeniesienie z pliku. Jego dwa pola dopina się przy odnotowaniu, zamiast dodawać wiersz.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM okres_wspolnika_zgloszenie WHERE okres_wspolnika_id = ? AND rodzaj = ? "
        "AND zlozenie_id IS NULL ORDER BY id DESC LIMIT 1",
        (okres_wspolnika_id, rodzaj),
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def dopnij_zlozenie(conn: sqlite3.Connection, wiersz_id: int, zlozono: date, zlozenie_id: int) -> None:
    conn.execute(
        "UPDATE okres_wspolnika_zgloszenie SET zlozono = ?, zlozenie_id = ? WHERE id = ?",
        (zlozono.isoformat(), zlozenie_id, wiersz_id),
    )


def dodaj_zgloszenie(
    conn: sqlite3.Connection,
    *,
    okres_wspolnika_id: int,
    rodzaj: str,
    zlozono: date,
    zlozenie_id: int,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO okres_wspolnika_zgloszenie (okres_wspolnika_id, rodzaj, zlozono, zlozenie_id, utworzono) "
        "VALUES (?, ?, ?, ?, ?)",
        (okres_wspolnika_id, rodzaj, zlozono.isoformat(), zlozenie_id, chwila_utc(teraz)),
    )
    return int(kursor.lastrowid or 0)


type OkresWspolnikaWiersz = tuple[int, str | None, str, str | None]


def okresy_nachodzace(conn: sqlite3.Connection, okres: Okres) -> tuple[OkresWspolnikaWiersz, ...]:
    # Okresy wspólnika, których nie wycofano, i te, które zachodzą na miesiąc: id, kod tytułu, początek i koniec.
    wiersze: list[OkresWspolnikaWiersz] = conn.execute(
        'SELECT id, kod_tytulu, od, "do" FROM okres_wspolnika WHERE wycofano IS NULL AND od <= ? '
        'AND ("do" IS NULL OR "do" >= ?) ORDER BY od, id',
        (okres.do.isoformat(), okres.od.isoformat()),
    ).fetchall()
    return tuple(wiersze)
