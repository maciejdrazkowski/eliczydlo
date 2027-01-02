"""SQL umów i polis: czynne wiersze, zapis, zamknięcie, wycofanie i skany przypięte do umowy.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Wycofanie zapisuje się
razem z odpięciem skanu, więc umowa wycofana nie ma już `dokument_id`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.silnik.baza.zapis import dodaj_zapis

TABELA = "umowa"

_KOLUMNY = (
    "u.id, u.rodzaj, u.nazwa, u.kontrahent, u.numer, u.data_wygasniecia, u.bezterminowa, "
    "u.zamknieta_dnia, u.dokument_id, u.uwagi, u.wycofano"
)
# Najpierw umowy z końcem od najwcześniejszego, potem bezterminowe.
_PORZADEK = "u.data_wygasniecia IS NULL, u.data_wygasniecia, u.id"

type _Wiersz = tuple[
    int, str, str, str | None, str | None, str | None, int, str | None, int | None, str | None, str | None
]


@dataclass(frozen=True, slots=True)
class WierszUmowy:
    id: int
    rodzaj: str
    nazwa: str
    kontrahent: str | None
    numer: str | None
    data_wygasniecia: date | None
    bezterminowa: bool
    zamknieta_dnia: date | None
    dokument_id: int | None
    uwagi: str | None
    wycofana: bool


def wstaw(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    rodzaj: str,
    nazwa: str,
    kontrahent: str | None,
    numer: str | None,
    data_wygasniecia: date | None,
    bezterminowa: bool,
    uwagi: str | None,
) -> int:
    return dodaj_zapis(
        conn,
        TABELA,
        {
            "rodzaj": rodzaj,
            "nazwa": nazwa,
            "kontrahent": kontrahent,
            "numer": numer,
            "data_wygasniecia": None if data_wygasniecia is None else data_wygasniecia.isoformat(),
            "bezterminowa": int(bezterminowa),
            "uwagi": uwagi,
        },
        teraz=teraz,
    )


def wiersz(conn: sqlite3.Connection, umowa_id: int) -> WierszUmowy | None:
    """Umowa bez względu na wycofanie, bo po zapisie trzeba pokazać ją także po wycofaniu."""
    wynik: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM umowa u WHERE u.id = ?", (umowa_id,)
    ).fetchone()
    return None if wynik is None else _wiersz(wynik)


def czynna(conn: sqlite3.Connection, umowa_id: int) -> WierszUmowy | None:
    # Zamknięta umowa też jest czynna, bo zamknięcie to tylko data. Wycofana już nie.
    wynik: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM umowa u WHERE u.id = ? AND u.wycofano IS NULL", (umowa_id,)
    ).fetchone()
    return None if wynik is None else _wiersz(wynik)


def lista(conn: sqlite3.Connection, z_zamknietymi: bool) -> tuple[WierszUmowy, ...]:
    warunek = (
        "u.wycofano IS NULL"
        if z_zamknietymi
        else "u.wycofano IS NULL AND u.zamknieta_dnia IS NULL"
    )
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM umowa u WHERE {warunek} ORDER BY {_PORZADEK}"
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def ustaw_dane(
    conn: sqlite3.Connection,
    umowa_id: int,
    *,
    nazwa: str,
    kontrahent: str | None,
    numer: str | None,
    data_wygasniecia: date | None,
    bezterminowa: bool,
    uwagi: str | None,
) -> None:
    conn.execute(
        "UPDATE umowa SET nazwa = ?, kontrahent = ?, numer = ?, data_wygasniecia = ?, bezterminowa = ?, "
        "uwagi = ? WHERE id = ?",
        (
            nazwa,
            kontrahent,
            numer,
            None if data_wygasniecia is None else data_wygasniecia.isoformat(),
            int(bezterminowa),
            uwagi,
            umowa_id,
        ),
    )


def ustaw_zamkniecie(conn: sqlite3.Connection, umowa_id: int, dzien: date | None) -> None:
    conn.execute(
        "UPDATE umowa SET zamknieta_dnia = ? WHERE id = ?",
        (None if dzien is None else dzien.isoformat(), umowa_id),
    )


def ustaw_dokument(conn: sqlite3.Connection, umowa_id: int, dokument_id: int | None) -> None:
    conn.execute("UPDATE umowa SET dokument_id = ? WHERE id = ?", (dokument_id, umowa_id))


def wycofaj(conn: sqlite3.Connection, umowa_id: int, wycofano: str) -> None:
    # Skan odpina się w tej samej zmianie, więc przywrócona umowa wraca bez skanu.
    conn.execute("UPDATE umowa SET wycofano = ?, dokument_id = NULL WHERE id = ?", (wycofano, umowa_id))


def przywroc(conn: sqlite3.Connection, umowa_id: int) -> None:
    conn.execute("UPDATE umowa SET wycofano = NULL WHERE id = ?", (umowa_id,))


def skany_przypiete(conn: sqlite3.Connection, umowa_id: int) -> tuple[int, ...]:
    """Czynne dokumenty przypięte do umowy. Szuka się ich po dokumencie, bo odpięcie w dokumentach nie czyści `umowa.dokument_id`."""
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT d.id FROM dokument d WHERE d.tabela = ? AND d.wiersz_id = ? AND d.wycofano IS NULL ORDER BY d.id",
        (TABELA, umowa_id),
    ).fetchall()
    return tuple(wiersz[0] for wiersz in wiersze)


def _wiersz(wiersz: _Wiersz) -> WierszUmowy:
    (
        id_,
        rodzaj,
        nazwa,
        kontrahent,
        numer,
        data_wygasniecia,
        bezterminowa,
        zamknieta_dnia,
        dokument_id,
        uwagi,
        wycofano,
    ) = wiersz
    return WierszUmowy(
        id=id_,
        rodzaj=rodzaj,
        nazwa=nazwa,
        kontrahent=kontrahent,
        numer=numer,
        data_wygasniecia=None if data_wygasniecia is None else date.fromisoformat(data_wygasniecia),
        bezterminowa=bool(bezterminowa),
        zamknieta_dnia=None if zamknieta_dnia is None else date.fromisoformat(zamknieta_dnia),
        dokument_id=dokument_id,
        uwagi=uwagi,
        wycofana=wycofano is not None,
    )
