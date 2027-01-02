"""SQL zgłoszeń do ZUS: wiersze okresu wspólnika i czynne złożenia. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.rdzen.dane_zlozenia import StatusZlozenia
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.zegar import WARSZAWA

# Złożenie czynne: nie jest cofnięte i nie zostało zastąpione nowszym wierszem. Zmiana statusu w rdzeniu
# dopisuje nowy wiersz z nowym `id`, więc `zlozenie_id` wiersza okresu trafia do zastąpionego złożenia.
# Dlatego dopasowanie idzie po kluczu: osoba, rodzaj i dzień zdarzenia. Odrzucone złożenie nie liczy się.
_CZYNNE = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zlozenie c WHERE c.cofa_id = z.id) AND z.status <> ?"


def zlozone(conn: sqlite3.Connection, okres_wspolnika_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM okres_wspolnika_zgloszenie w "
        "JOIN zlozenie l ON l.id = w.zlozenie_id "
        "JOIN zlozenie z ON z.osoba_id IS l.osoba_id AND z.rodzaj = l.rodzaj AND z.okres IS l.okres "
        f"WHERE w.okres_wspolnika_id = ? AND {_CZYNNE} LIMIT 1",
        (okres_wspolnika_id, StatusZlozenia.ODRZUCONE.value),
    ).fetchone()
    return wiersz is not None


def zlozono_dla(conn: sqlite3.Connection, osoba_id: int, rodzaj: str, zdarzenie: date) -> date | None:
    """Dzień złożenia czynnego zgłoszenia tego rodzaju za tę osobę i dzień zdarzenia, w dniu polskim."""
    wiersz: tuple[str] | None = conn.execute(
        "SELECT z.zlozono FROM zlozenie z "
        f"WHERE z.osoba_id = ? AND z.rodzaj = ? AND z.okres = ? AND {_CZYNNE} "
        "ORDER BY z.zlozono DESC, z.id DESC LIMIT 1",
        (osoba_id, rodzaj, zdarzenie.isoformat(), StatusZlozenia.ODRZUCONE.value),
    ).fetchone()
    if wiersz is None:
        return None
    # Złożenie zapisane o północy polskiej jest w UTC dniem wcześniej, więc dzień bierze się w strefie polskiej.
    return datetime.fromisoformat(wiersz[0]).astimezone(WARSZAWA).date()


def przeniesiony_wiersz(conn: sqlite3.Connection, okres_wspolnika_id: int, rodzaj: str) -> int | None:
    # Wiersz bez złożenia pochodzi z przeniesienia. Odnotowanie dopina mu złożenie zamiast dodawać wiersz.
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
    if kursor.lastrowid is None:
        raise ValueError("Sqlite nie oddał numeru wiersza zgłoszenia okresu.")
    return int(kursor.lastrowid)
