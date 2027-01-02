"""SQL obciążeń udziałów: odczyt obowiązujących okien, zapis nowego okna i wpisanie końca.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Nazwę wspólnika czyta się
z jego kartoteki, żeby lista i dziennik miały ją od razu.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.silnik.baza.zapis import dodaj_zapis

TABELA_OBCIAZENIA = "udzial_obciazenie"

_KOLUMNY = (
    "o.id, o.udzialowiec_id, u.nazwa, o.rodzaj, o.na_rzecz, o.liczba, o.prawo_glosu, o.od, o.\"do\""
)
_ZRODLO = "udzial_obciazenie AS o JOIN udzialowiec AS u ON u.id = o.udzialowiec_id"

type _WierszObciazenia = tuple[int, int, str, str, str, int, int, str, str | None]


@dataclass(frozen=True, slots=True)
class ObciazenieWiersz:
    id: int
    udzialowiec_id: int
    nazwa: str
    rodzaj: str
    na_rzecz: str
    liczba: int
    prawo_glosu: bool
    od: date
    do: date | None


def obciazenia_na_dzien(conn: sqlite3.Connection, dzien: date) -> tuple[ObciazenieWiersz, ...]:
    wiersze: list[_WierszObciazenia] = conn.execute(
        f'SELECT {_KOLUMNY} FROM {_ZRODLO} '
        'WHERE o.od <= ? AND COALESCE(o."do", \'9999-12-31\') >= ? ORDER BY o.id',
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchall()
    return tuple(_obciazenie(wiersz) for wiersz in wiersze)


def czynne_obciazenie(conn: sqlite3.Connection, obciazenie_id: int) -> ObciazenieWiersz | None:
    # Czynne to okno bez końca. Zakończone nie wraca, a drugie zakończenie odmawia.
    wiersz: _WierszObciazenia | None = conn.execute(
        f'SELECT {_KOLUMNY} FROM {_ZRODLO} WHERE o.id = ? AND o."do" IS NULL', (obciazenie_id,)
    ).fetchone()
    return None if wiersz is None else _obciazenie(wiersz)


def wstaw_obciazenie(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    udzialowiec_id: int,
    rodzaj: str,
    na_rzecz: str,
    liczba: int,
    prawo_glosu: bool,
    od: date,
) -> int:
    return dodaj_zapis(
        conn,
        TABELA_OBCIAZENIA,
        {
            "udzialowiec_id": udzialowiec_id,
            "rodzaj": rodzaj,
            "na_rzecz": na_rzecz,
            "liczba": liczba,
            "prawo_glosu": int(prawo_glosu),
            "od": od.isoformat(),
            "do": None,
        },
        teraz=teraz,
    )


def ustaw_koniec(conn: sqlite3.Connection, obciazenie_id: int, ostatni_dzien: date) -> None:
    conn.execute(
        'UPDATE udzial_obciazenie SET "do" = ? WHERE id = ?',
        (ostatni_dzien.isoformat(), obciazenie_id),
    )


def _obciazenie(wiersz: _WierszObciazenia) -> ObciazenieWiersz:
    (
        id_,
        udzialowiec_id,
        nazwa,
        rodzaj,
        na_rzecz,
        liczba,
        prawo_glosu,
        od,
        do,
    ) = wiersz
    return ObciazenieWiersz(
        id=id_,
        udzialowiec_id=udzialowiec_id,
        nazwa=nazwa,
        rodzaj=rodzaj,
        na_rzecz=na_rzecz,
        liczba=liczba,
        prawo_glosu=bool(prawo_glosu),
        od=date.fromisoformat(od),
        do=None if do is None else date.fromisoformat(do),
    )
