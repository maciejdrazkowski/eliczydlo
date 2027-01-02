"""SQL tabeli `cit_zaklad`: odczyt i zapisy przez `silnik.baza.zapis`. Nic tu nie liczy i nie sprawdza reguł."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from eliczydlo.moduly.cit.dane_zaklady import Zaklad
from eliczydlo.silnik.baza import zapis

_TABELA = "cit_zaklad"

# Wiersz czynny nie ma cofnięcia, a cofnięcie jest osobnym wierszem z `cofa_id`. Tak samo w każdym zapytaniu o czynne.
_CZYNNY = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_zaklad c WHERE c.cofa_id = z.id)"


@dataclass(frozen=True, slots=True)
class WierszZakladu:
    id: int
    zaklad: Zaklad


def czynne(conn: sqlite3.Connection, rok: int) -> tuple[WierszZakladu, ...]:
    wiersze: list[tuple[int, str, str, str, int]] = conn.execute(
        f"SELECT z.id, z.gmina, z.powiat, z.wojewodztwo, z.zatrudnieni FROM cit_zaklad AS z "
        f"WHERE z.rok = ? AND {_CZYNNY} ORDER BY z.id",
        (rok,),
    ).fetchall()
    return tuple(
        WierszZakladu(id=id_, zaklad=Zaklad(gmina=gmina, powiat=powiat, wojewodztwo=wojewodztwo, zatrudnieni=zatrudnieni))
        for id_, gmina, powiat, wojewodztwo, zatrudnieni in wiersze
    )


def dodaj(conn: sqlite3.Connection, rok: int, zaklad: Zaklad, teraz: datetime) -> int:
    return zapis.dodaj_zapis(
        conn,
        _TABELA,
        {
            "rok": rok,
            "gmina": zaklad.gmina,
            "powiat": zaklad.powiat,
            "wojewodztwo": zaklad.wojewodztwo,
            "zatrudnieni": zaklad.zatrudnieni,
        },
        teraz=teraz,
    )


def cofnij(conn: sqlite3.Connection, zaklad_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _TABELA, zaklad_id, powod=powod, teraz=teraz)
