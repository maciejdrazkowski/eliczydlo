"""SQL kartoteki kontroli i postępowań: tabela `postepowanie_podatkowe`. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_postepowania import (
    DodajPostepowanie,
    PodatekPostepowania,
    Postepowanie,
    RodzajPostepowania,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.okres import Okres

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[int, str, str, str, str, str, str, str | None, int | None, str | None]

_KOLUMNY = (
    "p.id, p.rodzaj, p.organ, p.podatek, p.od, p.\"do\", p.wszczeto, p.zakonczono, p.decyzja, "
    "p.doreczono_zawiadomienie"
)
# Wpis wycofany znika z odczytów, więc kolejna operacja na nim dostaje odmowę o nieznanym wpisie.
_CZYNNE = "p.wycofano IS NULL"


def dodaj(conn: sqlite3.Connection, p: DodajPostepowanie, okres: Okres, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO postepowanie_podatkowe "
        "(rodzaj, organ, podatek, od, \"do\", wszczeto, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            p.rodzaj.value,
            p.organ,
            p.podatek.value,
            okres.od.isoformat(),
            okres.do.isoformat(),
            p.wszczeto.isoformat(),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wczytaj(conn: sqlite3.Connection, postepowanie_id: int) -> Postepowanie | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM postepowanie_podatkowe p WHERE p.id = ? AND {_CZYNNE}",
        (postepowanie_id,),
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def dla_podatku_okresu(
    conn: sqlite3.Connection, podatek: PodatekPostepowania, okres: Okres
) -> tuple[Postepowanie, ...]:
    # Wpis zachodzi na okres, gdy jego początek jest nie później niż koniec okresu i odwrotnie, oba końce włącznie.
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM postepowanie_podatkowe p WHERE {_CZYNNE} "
        "AND p.podatek = ? AND p.od <= ? AND p.\"do\" >= ? ORDER BY p.id",
        (podatek.value, okres.do.isoformat(), okres.od.isoformat()),
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def wszystkie(conn: sqlite3.Connection) -> tuple[Postepowanie, ...]:
    # Jedno zapytanie na wszystkie podatki. Sortowanie daje najpierw wpisy w toku, każda grupa od najnowszego wszczęcia.
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM postepowanie_podatkowe p WHERE {_CZYNNE} "
        "ORDER BY (p.zakonczono IS NOT NULL), p.wszczeto DESC, p.id DESC"
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def zakoncz(conn: sqlite3.Connection, postepowanie_id: int, zakonczono: date, decyzja: bool | None) -> None:
    conn.execute(
        "UPDATE postepowanie_podatkowe SET zakonczono = ?, decyzja = ? WHERE id = ?",
        (zakonczono.isoformat(), None if decyzja is None else int(decyzja), postepowanie_id),
    )


def wznow(conn: sqlite3.Connection, postepowanie_id: int) -> None:
    # Decyzja wraca do NULL razem z zakończeniem, bo tabela wymaga ich zgodności.
    conn.execute(
        "UPDATE postepowanie_podatkowe SET zakonczono = NULL, decyzja = NULL WHERE id = ?",
        (postepowanie_id,),
    )


def zapisz_doreczenie(conn: sqlite3.Connection, postepowanie_id: int, doreczono: date) -> None:
    conn.execute(
        "UPDATE postepowanie_podatkowe SET doreczono_zawiadomienie = ? WHERE id = ?",
        (doreczono.isoformat(), postepowanie_id),
    )


def wycofaj(conn: sqlite3.Connection, postepowanie_id: int, teraz: datetime) -> None:
    conn.execute(
        "UPDATE postepowanie_podatkowe SET wycofano = ? WHERE id = ?",
        (chwila_utc(teraz), postepowanie_id),
    )


def _wpis(wiersz: _Surowy) -> Postepowanie:
    (id_, rodzaj, organ, podatek, od, do, wszczeto, zakonczono, decyzja, doreczono) = wiersz
    return Postepowanie(
        id=id_,
        rodzaj=RodzajPostepowania(rodzaj),
        organ=organ,
        podatek=PodatekPostepowania(podatek),
        okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
        wszczeto=date.fromisoformat(wszczeto),
        zakonczono=None if zakonczono is None else date.fromisoformat(zakonczono),
        decyzja=None if decyzja is None else bool(decyzja),
        doreczono_zawiadomienie=None if doreczono is None else date.fromisoformat(doreczono),
    )
