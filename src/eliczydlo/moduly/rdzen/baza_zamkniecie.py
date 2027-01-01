"""SQL zamknięć ksiąg: zapis, cofnięcie i odczyt czynnych zamknięć.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Tabela `zamkniecie`
zapisuje tylko ten moduł, więc żaden inny kod nie wstawia do niej wiersza.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime

from eliczydlo.moduly.rdzen.dane_zamkniecie import KsiegaZamykana, Zamkniecie
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.okres import Okres

# Czynne zamknięcie to takie, którego nie cofnięto. Cofnięcie jest osobnym wierszem.
_CZYNNE = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zamkniecie AS c WHERE c.cofa_id = z.id)"
_KOLUMNY = 'z.id, z.ksiega, z.od, z."do", z.suma_kontrolna, z.wersja_danych, z.obliczenie_id, z.utworzono'

type _Wiersz = tuple[int, str, str, str, str | None, str | None, int | None, str]


def wstaw_zamkniecie(
    conn: sqlite3.Connection,
    teraz: datetime,
    ksiega: KsiegaZamykana,
    okres: Okres,
    suma_kontrolna: str,
    wersja_danych: str,
    obliczenie_id: int | None,
) -> int:
    return dodaj_zapis(
        conn,
        "zamkniecie",
        {
            "ksiega": ksiega.value,
            "od": okres.od.isoformat(),
            "do": okres.do.isoformat(),
            "suma_kontrolna": suma_kontrolna,
            "wersja_danych": wersja_danych,
            "obliczenie_id": obliczenie_id,
        },
        teraz=teraz,
    )


def cofnij_zamkniecie(conn: sqlite3.Connection, teraz: datetime, zamkniecie_id: int, powod: str) -> int:
    return cofnij(conn, "zamkniecie", zamkniecie_id, powod=powod, teraz=teraz)


def zamkniecie_czynne(conn: sqlite3.Connection, zamkniecie_id: int) -> Zamkniecie | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM zamkniecie AS z WHERE z.id = ? AND {_CZYNNE}", (zamkniecie_id,)
    ).fetchone()
    return None if wiersz is None else _zamkniecie(wiersz)


def zamkniecia_czynne(conn: sqlite3.Connection, ksiega: KsiegaZamykana, okres: Okres) -> tuple[Zamkniecie, ...]:
    """Czynne zamknięcia księgi, które choć jednym dniem zachodzą na okres. Sortowane po początku, potem po końcu."""
    wiersze: list[_Wiersz] = conn.execute(
        f'SELECT {_KOLUMNY} FROM zamkniecie AS z WHERE z.ksiega = ? AND z.od <= ? AND z."do" >= ? '
        f"AND {_CZYNNE} ORDER BY z.od, z.\"do\", z.id",
        (ksiega.value, okres.do.isoformat(), okres.od.isoformat()),
    ).fetchall()
    return tuple(_zamkniecie(wiersz) for wiersz in wiersze)


def _zamkniecie(wiersz: _Wiersz) -> Zamkniecie:
    id_, ksiega, od, do, suma_kontrolna, wersja_danych, obliczenie_id, utworzono = wiersz
    # Zapis czasu jest w UTC z końcówką `Z`, więc wczytujemy go jako UTC, a nie jako czas hosta.
    return Zamkniecie(
        id=id_,
        ksiega=KsiegaZamykana(ksiega),
        okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
        suma_kontrolna=suma_kontrolna,
        wersja_danych=wersja_danych,
        obliczenie_id=obliczenie_id,
        utworzono=datetime.strptime(utworzono, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC),
    )
