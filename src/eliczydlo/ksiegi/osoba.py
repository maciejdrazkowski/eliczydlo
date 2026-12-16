"""Osoba odpowiedzialna za treść zapisów (UoR art. 14 ust. 4).

Przy prowadzeniu ksiąg komputerowo zapis księgowy ma nieść dane, po których
ustala się osobę odpowiedzialną za jego treść. Program bierze tę osobę z
tabeli `osoba_odpowiedzialna_ksiag` na dzień zaksięgowania i wpisuje ją na
dekrecie. Brak obowiązującej osoby to odmowa, nie wartość zastępcza.

Osoba jest jedna dla okresu, a nie podawana przy każdym dekrecie. Każdy
dekret i tak dostaje ją na stałe przy zapisie, więc zmiana osoby nie
przepisuje historii: wpływa tylko na dekrety zaksięgowane od jej `od`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import KsiegiError
from eliczydlo.core.transakcja import transakcja


@dataclass(frozen=True)
class OsobaKsiag:
    nazwa: str
    od: date


def _z_wiersza(wiersz: sqlite3.Row) -> OsobaKsiag:
    return OsobaKsiag(nazwa=str(wiersz["nazwa"]), od=date.fromisoformat(str(wiersz["od"])))


def ustal(conn: sqlite3.Connection, *, nazwa: str, od: date) -> None:
    """Wskazuje osobę odpowiedzialną od dnia `od`.

    Jeden wpis na dzień `od`: dwie osoby tego samego dnia to pytanie, kto
    odpowiada, na które program nie odpowie, więc odmawia drugiego wpisu."""
    nazwa = nazwa.strip()
    if not nazwa:
        raise KsiegiError(
            "Osoba odpowiedzialna za księgi musi mieć nazwę. Zapis bez niej nie "
            "nosi danych, po których ustala się osobę odpowiedzialną (UoR art. 14 ust. 4).",
            kod="ksiegi.osoba_pusta",
        )
    with transakcja(conn):
        istnieje = conn.execute(
            "SELECT 1 FROM osoba_odpowiedzialna_ksiag WHERE od = ?", (od.isoformat(),)
        ).fetchone()
        if istnieje is not None:
            raise KsiegiError(
                f"Osoba odpowiedzialna już jest wskazana od {od.isoformat()}. "
                "Zmiana osoby wymaga wpisu z innym dniem obowiązywania; "
                "poprzedniego wpisu program nie przepisuje.",
                kod="ksiegi.osoba_juz_wskazana",
            )
        conn.execute(
            "INSERT INTO osoba_odpowiedzialna_ksiag (nazwa, od) VALUES (?, ?)",
            (nazwa, od.isoformat()),
        )


def historia(conn: sqlite3.Connection) -> list[OsobaKsiag]:
    conn.row_factory = sqlite3.Row
    return [
        _z_wiersza(w)
        for w in conn.execute("SELECT nazwa, od FROM osoba_odpowiedzialna_ksiag ORDER BY od").fetchall()
    ]


def obowiazujaca(conn: sqlite3.Connection, na_dzien: date) -> OsobaKsiag | None:
    """Osoba wskazana najpóźniej w dniu `na_dzien` albo `None`."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT nazwa, od FROM osoba_odpowiedzialna_ksiag WHERE od <= ? ORDER BY od DESC LIMIT 1",
        (na_dzien.isoformat(),),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def wymagaj_obowiazujacej(conn: sqlite3.Connection, na_dzien: date) -> str:
    """Nazwa osoby odpowiedzialnej na dzień zaksięgowania albo odmowa.

    Odmowa pada przed jakimkolwiek zapisem, więc dekret bez osoby nie
    powstaje nawet jako roboczy."""
    osoba = obowiazujaca(conn, na_dzien)
    if osoba is None:
        raise KsiegiError(
            f"Brak osoby odpowiedzialnej za księgi na dzień {na_dzien.isoformat()} "
            "(UoR art. 14 ust. 4). Wskaż ją poleceniem `ksiegi osoba ustal` "
            "z dniem obowiązywania nie późniejszym niż ten dzień. Żaden wiersz nie powstał.",
            kod="ksiegi.osoba_brak",
        )
    return osoba.nazwa
