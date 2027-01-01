"""Wiersze `wykonanie_operacji`: jedyne miejsce, które je zapisuje i czyta.

Moduł nie zna operacji ani ich wyników. Stan, wynik i odmowę w postaci tekstu ustala
`eliczydlo.operacje.wykonanie`, a tabelę tworzy migracja rdzenia. Kolejka zadań w tle
to zapytania o te same wiersze, więc też leżą tutaj.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from eliczydlo.silnik.baza.chwila import chwila_utc


@dataclass(frozen=True, slots=True)
class Wiersz:
    operacja: str
    skrot_danych: str
    stan: str
    wynik_json: str | None
    odmowa_json: str | None
    podglad_json: str | None
    skrot_podgladu: str | None


@dataclass(frozen=True, slots=True)
class Zadanie:
    id_polecenia: str
    id_grupy: str | None
    operacja: str
    osoba: str
    dane_json: str


def czytaj(conn: sqlite3.Connection, id_polecenia: str) -> Wiersz | None:
    rzad: tuple[str, str, str, str | None, str | None, str | None, str | None] | None = conn.execute(
        "SELECT operacja, skrot_danych, stan, wynik_json, odmowa_json, podglad_json, skrot_podgladu "
        "FROM wykonanie_operacji WHERE id_polecenia = ?",
        (id_polecenia,),
    ).fetchone()
    if rzad is None:
        return None
    return Wiersz(*rzad)


def czytaj_nieodrzucone(
    conn: sqlite3.Connection, operacja: str, skrot_danych: str, pomin: str
) -> tuple[tuple[str, str], ...]:
    # Odmowa i błąd przed wysłaniem nie zostawiają skutku, więc ich wiersze pomijamy.
    # Pozostałe mogły dojść do usługi: otwarte mogą jeszcze dojść, a wykonane dotarły
    # i nie wolno ich wysłać drugi raz.
    wiersze: list[tuple[str, str]] = conn.execute(
        "SELECT id_polecenia, stan FROM wykonanie_operacji "
        "WHERE operacja = ? AND skrot_danych = ? AND id_polecenia <> ? "
        "AND stan IN ('zlecone', 'w_toku', 'niepewne', 'wykonane') ORDER BY id",
        (operacja, skrot_danych, pomin),
    ).fetchall()
    return tuple(wiersze)


def wstaw(
    conn: sqlite3.Connection,
    *,
    id_polecenia: str,
    id_grupy: str | None,
    operacja: str,
    wejscie: str,
    osoba: str,
    dane_json: str,
    skrot_danych: str,
    podglad_json: str | None,
    skrot_podgladu: str | None,
    stan: str,
    teraz: datetime,
) -> None:
    chwila = chwila_utc(teraz)
    # Rozpoczęcie znaczy tyle co zajęcie wiersza, więc zlecone zadanie jeszcze go nie ma.
    rozpoczeto = chwila if stan == "w_toku" else None
    conn.execute(
        "INSERT INTO wykonanie_operacji (id_polecenia, id_grupy, operacja, wejscie, osoba, dane_json, "
        "skrot_danych, podglad_json, skrot_podgladu, stan, zlecono, rozpoczeto, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            id_polecenia,
            id_grupy,
            operacja,
            wejscie,
            osoba,
            dane_json,
            skrot_danych,
            podglad_json,
            skrot_podgladu,
            stan,
            chwila,
            rozpoczeto,
            chwila,
        ),
    )


def ponow(conn: sqlite3.Connection, id_polecenia: str, teraz: datetime) -> None:
    # Poprzednia próba nic nie zapisała, więc wiersz wraca do w_toku z czystym stanem końcowym.
    conn.execute(
        "UPDATE wykonanie_operacji SET stan = 'w_toku', rozpoczeto = ?, zakonczono = NULL, "
        "wynik_json = NULL, odmowa_json = NULL WHERE id_polecenia = ?",
        (chwila_utc(teraz), id_polecenia),
    )


def zapisz_koniec(
    conn: sqlite3.Connection,
    id_polecenia: str,
    stan: str,
    wynik_json: str | None,
    odmowa_json: str | None,
    teraz: datetime,
) -> None:
    conn.execute(
        "UPDATE wykonanie_operacji SET stan = ?, wynik_json = ?, odmowa_json = ?, zakonczono = ? "
        "WHERE id_polecenia = ?",
        (stan, wynik_json, odmowa_json, chwila_utc(teraz), id_polecenia),
    )


def kandydaci(conn: sqlite3.Connection) -> tuple[Zadanie, ...]:
    # Zlecone albo porzucone w toku, w kolejności zlecenia. Wiersz w toku innego dokumentu
    # tej samej grupy wstrzymuje resztę grupy, a sam porzucony wiersz wraca do wykonania.
    wiersze: list[tuple[str, str | None, str, str, str]] = conn.execute(
        "SELECT o.id_polecenia, o.id_grupy, o.operacja, o.osoba, o.dane_json "
        "FROM wykonanie_operacji AS o "
        "WHERE o.stan IN ('zlecone', 'w_toku') AND NOT EXISTS ("
        "  SELECT 1 FROM wykonanie_operacji AS inny "
        "  WHERE inny.id_grupy = o.id_grupy AND inny.stan = 'w_toku' AND inny.id <> o.id) "
        "ORDER BY o.id"
    ).fetchall()
    return tuple(Zadanie(*wiersz) for wiersz in wiersze)


def grupa_zajeta(conn: sqlite3.Connection, id_grupy: str, id_polecenia: str) -> bool:
    # Wynik jest aktualny tylko po zajęciu blokady grupy, bo wtedy żaden wykonawca nie startuje dokumentu.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM wykonanie_operacji WHERE id_grupy = ? AND stan = 'w_toku' AND id_polecenia <> ? LIMIT 1",
        (id_grupy, id_polecenia),
    ).fetchone()
    return wiersz is not None


def wiersze_grupy(conn: sqlite3.Connection, id_grupy: str) -> tuple[tuple[str, str, str], ...]:
    # Wykonania jednej grupy w kolejności zlecenia: (id_polecenia, operacja, stan). Firmę wybiera połączenie.
    # Cała grupa ma jeden czas zlecenia, a id_polecenia to skrót, więc kolejność daje tylko `id` wiersza.
    wiersze: list[tuple[str, str, str]] = conn.execute(
        "SELECT id_polecenia, operacja, stan FROM wykonanie_operacji WHERE id_grupy = ? ORDER BY id",
        (id_grupy,),
    ).fetchall()
    return tuple(wiersze)


def skrot_zapisu(dane_json: str) -> str:
    # Ten sam skrót co przy wierszach wysyłki, żeby powtórka porównywała dane tym samym sposobem.
    return hashlib.sha256(dane_json.encode("utf-8")).hexdigest()


def zapisz_program(
    conn: sqlite3.Connection,
    *,
    id_polecenia: str,
    operacja: str,
    wejscie: str,
    osoba: str,
    dane_json: str,
    wynik_json: str,
    teraz: datetime,
) -> None:
    # Operacja programu nie ma podglądu ani kolejki, więc jej wiersz powstaje od razu jako zakończony.
    wstaw(
        conn,
        id_polecenia=id_polecenia,
        id_grupy=None,
        operacja=operacja,
        wejscie=wejscie,
        osoba=osoba,
        dane_json=dane_json,
        skrot_danych=skrot_zapisu(dane_json),
        podglad_json=None,
        skrot_podgladu=None,
        stan="zlecone",
        teraz=teraz,
    )
    zapisz_koniec(conn, id_polecenia, "wykonane", wynik_json, None, teraz)
