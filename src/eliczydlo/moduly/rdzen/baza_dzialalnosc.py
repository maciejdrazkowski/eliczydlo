"""SQL okresów zawieszenia: zapis, wznowienie i wycofanie. Reguł tu nie ma, sprawdza je usługa.

`okres_zawieszenia` jest kartoteką, więc wznowienie i wycofanie to zwykły UPDATE. Wpis w dzienniku
pisze usługa w tej samej transakcji.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.rdzen.dane_dzialalnosc import OkresZawieszenia, Zatrudnienie
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.zapis import dodaj_zapis

_KOLUMNY = (
    'id, rejestr, podstawa, od, "do", zatrudnienie, dzien_wniosku, dzien_wniosku_wznowienia, '
    "wszyscy_wspolnicy, przychody_kasowo"
)
type _Wiersz = tuple[
    int, str, str, str, str | None, str | None, str | None, str | None, int | None, int | None
]

_ZATRUDNIENIE_Z_BAZY: dict[str, Zatrudnienie] = {
    "brak": Zatrudnienie.BRAK,
    "tylko_na_urlopach": Zatrudnienie.TYLKO_NA_URLOPACH,
}
_ZATRUDNIENIE_DO_BAZY: dict[Zatrudnienie, str] = {
    wartosc: klucz for klucz, wartosc in _ZATRUDNIENIE_Z_BAZY.items()
}


def wstaw_okres(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    rejestr: str,
    podstawa: str,
    od: date,
    do: date | None,
    zatrudnienie: Zatrudnienie,
    dzien_wniosku: date | None,
    wszyscy_wspolnicy: bool | None,
    przychody_kasowo: bool | None,
) -> int:
    return dodaj_zapis(
        conn,
        "okres_zawieszenia",
        {
            "rejestr": rejestr,
            "podstawa": podstawa,
            "od": od.isoformat(),
            "do": _iso(do),
            "zatrudnienie": _ZATRUDNIENIE_DO_BAZY[zatrudnienie],
            "dzien_wniosku": _iso(dzien_wniosku),
            "wszyscy_wspolnicy": _bool_do_bazy(wszyscy_wspolnicy),
            "przychody_kasowo": _bool_do_bazy(przychody_kasowo),
        },
        teraz=teraz,
    )


def zawieszenia_czynne(conn: sqlite3.Connection) -> tuple[OkresZawieszenia, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM okres_zawieszenia WHERE wycofano IS NULL ORDER BY od, id"
    ).fetchall()
    return tuple(_okres(wiersz) for wiersz in wiersze)


def zawieszenie_czynne(conn: sqlite3.Connection, zawieszenie_id: int) -> OkresZawieszenia | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM okres_zawieszenia WHERE id = ? AND wycofano IS NULL", (zawieszenie_id,)
    ).fetchone()
    return None if wiersz is None else _okres(wiersz)


def ustaw_wznowienie(
    conn: sqlite3.Connection, zawieszenie_id: int, do: date, dzien_wniosku_wznowienia: date | None
) -> None:
    conn.execute(
        'UPDATE okres_zawieszenia SET "do" = ?, dzien_wniosku_wznowienia = ? WHERE id = ?',
        (do.isoformat(), _iso(dzien_wniosku_wznowienia), zawieszenie_id),
    )


def wycofaj(conn: sqlite3.Connection, zawieszenie_id: int, teraz: datetime) -> None:
    conn.execute(
        "UPDATE okres_zawieszenia SET wycofano = ? WHERE id = ?",
        (chwila_utc(teraz), zawieszenie_id),
    )


def _okres(wiersz: _Wiersz) -> OkresZawieszenia:
    id_, rejestr, podstawa, od, do, zatrudnienie, dzien_wniosku, dzien_wniosku_wznowienia, wszyscy, kasowo = wiersz
    return OkresZawieszenia(
        id=id_,
        rejestr=rejestr,
        podstawa=podstawa,
        od=date.fromisoformat(od),
        do=_data(do),
        zatrudnienie=None if zatrudnienie is None else _ZATRUDNIENIE_Z_BAZY[zatrudnienie],
        dzien_wniosku=_data(dzien_wniosku),
        dzien_wniosku_wznowienia=_data(dzien_wniosku_wznowienia),
        wszyscy_wspolnicy=_bool_z_bazy(wszyscy),
        przychody_kasowo=_bool_z_bazy(kasowo),
    )


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _bool_do_bazy(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _bool_z_bazy(wartosc: int | None) -> bool | None:
    return None if wartosc is None else bool(wartosc)
