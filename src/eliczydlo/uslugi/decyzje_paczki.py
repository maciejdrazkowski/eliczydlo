"""Decyzje człowieka przy pozycjach paczki miesiąca: zapamiętana odpowiedź na pytanie i jej stan.

Tabela `decyzja_paczki` (migracja 0491) trzyma jedną czynną decyzję na klucz pozycji. Nowa decyzja zastępuje poprzednią,
która zostaje jako ślad ze stanem `zastapiona`. Zapis i zamknięcie idą w transakcji, więc wpis dziennika zostaje
razem ze zmianą.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Literal

from eliczydlo.core import dziennik
from eliczydlo.core.transakcja import transakcja


@dataclass(frozen=True)
class DecyzjaPaczki:
    id: int
    klucz: str
    odcisk_danych: str
    powod: str
    uwaga: str
    operacja: str | None
    argumenty: tuple[tuple[str, str], ...]
    zapamietaj: bool


def _argumenty_z_json(tekst: str | None) -> tuple[tuple[str, str], ...]:
    if tekst is None:
        return ()
    return tuple((str(k), str(v)) for k, v in json.loads(tekst))


def czynne(conn: sqlite3.Connection) -> dict[str, DecyzjaPaczki]:
    """Czynne decyzje po kluczu pozycji. Czysty odczyt."""
    wiersze = conn.execute(
        "SELECT id, klucz, odcisk_danych, powod, uwaga, operacja, argumenty, zapamietaj "
        "FROM decyzja_paczki WHERE stan = 'czynna'"
    ).fetchall()
    return {
        str(w[1]): DecyzjaPaczki(
            id=int(w[0]),
            klucz=str(w[1]),
            odcisk_danych=str(w[2]),
            powod=str(w[3]),
            uwaga=str(w[4]),
            operacja=None if w[5] is None else str(w[5]),
            argumenty=_argumenty_z_json(w[6]),
            zapamietaj=bool(w[7]),
        )
        for w in wiersze
    }


def zapisz(conn: sqlite3.Connection, decyzja: DecyzjaPaczki) -> int:
    """Zapisuje nową czynną decyzję klucza. Poprzednia czynna dostaje stan `zastapiona` i czas zamknięcia.
    Zwraca id nowego wiersza."""
    argumenty = None if decyzja.operacja is None else json.dumps([list(p) for p in decyzja.argumenty])
    with transakcja(conn):
        conn.execute(
            "UPDATE decyzja_paczki SET stan = 'zastapiona', zamknieto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE klucz = ? AND stan = 'czynna'",
            (decyzja.klucz,),
        )
        wiersz_id = int(
            conn.execute(
                "INSERT INTO decyzja_paczki (klucz, odcisk_danych, powod, uwaga, operacja, argumenty, zapamietaj) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (
                    decyzja.klucz,
                    decyzja.odcisk_danych,
                    decyzja.powod,
                    decyzja.uwaga,
                    decyzja.operacja,
                    argumenty,
                    1 if decyzja.zapamietaj else 0,
                ),
            ).fetchone()[0]
        )
        dziennik.zapisz(
            conn,
            operacja="decyzja_paczki_zapisana",
            encja="decyzja_paczki",
            encja_id=wiersz_id,
            dane_po={"klucz": decyzja.klucz, "powod": decyzja.powod, "operacja": decyzja.operacja},
        )
    return wiersz_id


def zamknij(conn: sqlite3.Connection, klucz: str, stan: Literal["wykonana", "wycofana"]) -> None:
    """Zamyka czynną decyzję klucza stanem `wykonana` albo `wycofana`. Bez czynnej decyzji nic nie robi.
    Przy `wycofana` zostaje wpis dziennika `decyzja_paczki_wycofana`."""
    with transakcja(conn):
        wiersz = conn.execute(
            "UPDATE decyzja_paczki SET stan = ?, zamknieto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE klucz = ? AND stan = 'czynna' RETURNING id",
            (stan, klucz),
        ).fetchone()
        if wiersz is not None and stan == "wycofana":
            dziennik.zapisz(
                conn,
                operacja="decyzja_paczki_wycofana",
                encja="decyzja_paczki",
                encja_id=int(wiersz[0]),
                dane_po={"klucz": klucz},
            )
