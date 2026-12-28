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
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja


@dataclass(frozen=True)
class OsobaKsiag:
    nazwa: str
    od: date


def _z_wiersza(wiersz: sqlite3.Row) -> OsobaKsiag:
    return OsobaKsiag(nazwa=str(wiersz["nazwa"]), od=date.fromisoformat(str(wiersz["od"])))


def ustal(conn: sqlite3.Connection, *, nazwa: str, od: date) -> None:
    """Wskazuje osobę odpowiedzialną od dnia `od`.

    Jeden wpis na dzień `od`. Drugi wpis na ten dzień poprawia nazwę, dopóki żaden dekret z jej okresu
    nie nosi starej; potem odmawia, bo dekret ma nazwę na stałe."""
    nazwa = nazwa.strip()
    if not nazwa:
        raise KsiegiError(
            "Osoba odpowiedzialna za księgi musi mieć nazwę. Zapis bez niej nie "
            "nosi danych, po których ustala się osobę odpowiedzialną (UoR art. 14 ust. 4).",
            kod="ksiegi.osoba_pusta",
        )
    with transakcja(conn):
        wpis = conn.execute(
            "SELECT id, nazwa FROM osoba_odpowiedzialna_ksiag WHERE od = ?", (od.isoformat(),)
        ).fetchone()
        if wpis is not None:
            _popraw_nazwe(
                conn, wpis_id=int(wpis[0]), dotychczasowa=str(wpis[1]), nazwa=nazwa, od=od
            )
            return
        conn.execute(
            "INSERT INTO osoba_odpowiedzialna_ksiag (nazwa, od) VALUES (?, ?)",
            (nazwa, od.isoformat()),
        )


def _popraw_nazwe(
    conn: sqlite3.Connection, *, wpis_id: int, dotychczasowa: str, nazwa: str, od: date
) -> None:
    """Zmienia nazwę wpisu na dzień `od`, o ile żaden dekret z jego okresu nie nosi dotychczasowej nazwy.

    Okres wpisu kończy się dniem przed następnym `od`. Dekret ma nazwę zapisaną na stałe, więc poprawka po nim
    rozjechałaby się z dekretami, a ich nie da się przepisać."""
    if dotychczasowa == nazwa:
        return
    nastepne = conn.execute(
        "SELECT MIN(od) FROM osoba_odpowiedzialna_ksiag WHERE od > ?", (od.isoformat(),)
    ).fetchone()[0]
    dekret_w_okresie = conn.execute(
        "SELECT 1 FROM dekret WHERE data_zaksiegowania >= ? AND (? IS NULL OR data_zaksiegowania < ?) LIMIT 1",
        (od.isoformat(), nastepne, nastepne),
    ).fetchone()
    if dekret_w_okresie is not None:
        raise KsiegiError(
            f"Osoba odpowiedzialna od {od.isoformat()} już jest wskazana, a dekrety z tego okresu nosza ją na stałe. "
            "Poprawić nazwę można tylko przed pierwszym dekretem. Zmiana osoby od innego dnia wymaga nowego wpisu "
            "z późniejszą datą; poprzedniego wpisu program nie przepisuje.",
            kod="ksiegi.osoba_juz_wskazana",
        )
    conn.execute("UPDATE osoba_odpowiedzialna_ksiag SET nazwa = ? WHERE id = ?", (nazwa, wpis_id))
    core_dziennik.zapisz(
        conn,
        operacja="poprawka_osoby_odpowiedzialnej",
        encja="osoba_odpowiedzialna_ksiag",
        encja_id=wpis_id,
        dane_przed={"nazwa": dotychczasowa, "od": od.isoformat()},
        dane_po={"nazwa": nazwa, "od": od.isoformat()},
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
