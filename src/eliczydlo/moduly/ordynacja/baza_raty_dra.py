"""SQL podziału wpłat raty ZUS_DRA na składki: czynne wiersze, zapisy, storno i decyzje ZUS DRA osoby. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescDra, CzescWplatyDra
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

TABELA_SKLADEK = "decyzja_organu_wplata_skladka"

# Wiersz jest czynny, gdy sam nie jest stornem i żaden storno na niego nie wskazuje.
_CZYNNE = (
    "s.rodzaj_zapisu <> 'storno' AND NOT EXISTS "
    "(SELECT 1 FROM decyzja_organu_wplata_skladka c WHERE c.koryguje_id = s.id AND c.rodzaj_zapisu = 'storno')"
)

type _Czynny = tuple[int, str, int | None, int]


def skladki_czynne(conn: sqlite3.Connection, wplata_id: int) -> tuple[CzescWplatyDra, ...]:
    wiersze: list[_Czynny] = conn.execute(
        f"SELECT s.id, s.rodzaj, s.osoba_id, s.kwota_gr FROM {TABELA_SKLADEK} s "
        f"WHERE s.wplata_id = ? AND {_CZYNNE} ORDER BY s.id",
        (wplata_id,),
    ).fetchall()
    return tuple(
        CzescWplatyDra(rodzaj=CzescDra(rodzaj), kwota=z_groszy(kwota_gr), osoba_id=osoba_id)
        for _, rodzaj, osoba_id, kwota_gr in wiersze
    )


def dodaj_skladki(
    conn: sqlite3.Connection, wplata_id: int, skladki: tuple[CzescWplatyDra, ...], teraz: datetime
) -> None:
    for czesc in skladki:
        zapis.dodaj_zapis(
            conn,
            TABELA_SKLADEK,
            {
                "wplata_id": wplata_id,
                "rodzaj": czesc.rodzaj.value,
                "osoba_id": czesc.osoba_id,
                "kwota_gr": na_grosze(czesc.kwota),
                "rodzaj_zapisu": "pierwotny",
                "koryguje_id": None,
                "powod_korekty": None,
            },
            teraz=teraz,
        )


def storno_skladek(
    conn: sqlite3.Connection, wplata_id: int, storno_wplaty_id: int, powod: str, teraz: datetime
) -> None:
    # Storno wpłaty dostaje własne wiersze podziału, więc każdy czynny wiersz odwraca się na numer storna.
    wiersze: list[tuple[int]] = conn.execute(
        f"SELECT s.id FROM {TABELA_SKLADEK} s WHERE s.wplata_id = ? AND {_CZYNNE} ORDER BY s.id",
        (wplata_id,),
    ).fetchall()
    for (skladka_id,) in wiersze:
        zapis.stornuj(
            conn, TABELA_SKLADEK, skladka_id, naglowek={"wplata_id": storno_wplaty_id}, powod=powod, teraz=teraz
        )


def decyzje_zus_dra(conn: sqlite3.Connection, osoba_id: int | None) -> tuple[int, ...]:
    # `osoba_id` `None` to firma albo właściciel JDG, tak jak w kartotece decyzji.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT id FROM decyzja_organu WHERE zobowiazanie = 'zus-dra' AND COALESCE(osoba_id, 0) = COALESCE(?, 0) "
        "AND wycofano IS NULL ORDER BY okres, id",
        (osoba_id,),
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def suma_skladek(conn: sqlite3.Connection, wplata_id: int) -> Decimal:
    return sum((czesc.kwota for czesc in skladki_czynne(conn, wplata_id)), Decimal(0))
