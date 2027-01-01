"""SQL statusów osób i stopy wypadkowej płatnika. Reguł tu nie ma, sprawdza je usługa.

Odczyty biorą tylko czynne wpisy, czyli z `wycofany_nr = 0`. Nowe wiersze idą przez `dodaj_zapis`,
a zmiany dat i wycofanie to zwykłe UPDATE-y, których nakładanie pilnują wyzwalacze klasy OKNO.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import dodaj_zapis

# Okno bez końca ma w bazie NULL. Do porównań wstawiamy dzień tak odległy, że żadna data w programie go nie przekroczy.
_KONIEC_SWIATA = "9999-12-31"
_STATUSY = "osoba_status"
_STOPY = "stopa_wypadkowa_platnika"

_KOLUMNY_STATUSU = 'id, osoba_id, rodzaj, od, "do", wartosc, podstawa, wycofany_nr'
_KOLUMNY_STOPY = 'id, od, "do", stopa, podstawa'

type _SurowyStatus = tuple[int, int, str, str, str | None, str, str, int]
type _SurowaStopa = tuple[int, str, str | None, str, str]


@dataclass(frozen=True, slots=True)
class WierszStatusu:
    id: int
    osoba_id: int
    rodzaj: str
    od: str
    do: str | None
    wartosc: str
    podstawa: str
    wycofany_nr: int


@dataclass(frozen=True, slots=True)
class WierszStopy:
    id: int
    od: str
    do: str | None
    stopa: str
    podstawa: str


def czynne_zachodzace(
    conn: sqlite3.Connection, osoba_id: int, rodzaj: str | None, od: date, do: date | None
) -> tuple[WierszStatusu, ...]:
    """Czynne statusy osoby, których okno nachodzi na przedział `od`..`do`, bez przycinania."""
    koniec = _KONIEC_SWIATA if do is None else do.isoformat()
    warunki = 'osoba_id = ? AND od <= ? AND COALESCE("do", ?) >= ?'
    parametry: tuple[int | str, ...] = (osoba_id, koniec, _KONIEC_SWIATA, od.isoformat())
    if rodzaj is not None:
        warunki = f"{warunki} AND rodzaj = ?"
        parametry = (*parametry, rodzaj)
    wiersze: list[_SurowyStatus] = conn.execute(
        f"SELECT {_KOLUMNY_STATUSU} FROM {_STATUSY} WHERE wycofany_nr = 0 AND {warunki} ORDER BY rodzaj, od, id",
        parametry,
    ).fetchall()
    return tuple(_status(wiersz) for wiersz in wiersze)


def otwarte_wczesniej(conn: sqlite3.Connection, osoba_id: int, rodzaj: str, od: date) -> WierszStatusu | None:
    """Czynny status bez końca, który zaczął się przed `od`."""
    wiersz: _SurowyStatus | None = conn.execute(
        f'SELECT {_KOLUMNY_STATUSU} FROM {_STATUSY} WHERE wycofany_nr = 0 AND osoba_id = ? AND rodzaj = ? '
        'AND "do" IS NULL AND od < ? ORDER BY od, id LIMIT 1',
        (osoba_id, rodzaj, od.isoformat()),
    ).fetchone()
    return None if wiersz is None else _status(wiersz)


def wczytaj_status(conn: sqlite3.Connection, status_id: int) -> WierszStatusu | None:
    wiersz: _SurowyStatus | None = conn.execute(
        f"SELECT {_KOLUMNY_STATUSU} FROM {_STATUSY} WHERE id = ?",
        (status_id,),
    ).fetchone()
    return None if wiersz is None else _status(wiersz)


def wstaw_status(
    conn: sqlite3.Connection,
    teraz: datetime,
    osoba_id: int,
    rodzaj: str,
    od: date,
    do: date | None,
    wartosc: str,
    podstawa: str,
) -> int:
    naglowek: dict[str, SqlWartosc] = {
        "osoba_id": osoba_id,
        "rodzaj": rodzaj,
        "od": od.isoformat(),
        "do": None if do is None else do.isoformat(),
        "wartosc": wartosc,
        "podstawa": podstawa,
    }
    return dodaj_zapis(conn, _STATUSY, naglowek, teraz=teraz)


def zamknij_status(conn: sqlite3.Connection, status_id: int, ostatni_dzien: date) -> None:
    _aktualizuj(conn, _STATUSY, status_id, {"do": ostatni_dzien.isoformat()})


def wycofaj_status(conn: sqlite3.Connection, status_id: int) -> None:
    # Wycofany wpis wskazuje siebie numerem wycofania, więc przestaje być czynny i nie blokuje nowego okna.
    conn.execute(f"UPDATE {_STATUSY} SET wycofany_nr = id WHERE id = ?", (status_id,))


def otwarta_stopa(conn: sqlite3.Connection) -> WierszStopy | None:
    # Dwie stopy bez końca nałożyłyby się na siebie, więc baza dopuszcza tylko jedną.
    wiersz: _SurowaStopa | None = conn.execute(
        f'SELECT {_KOLUMNY_STOPY} FROM {_STOPY} WHERE "do" IS NULL',
    ).fetchone()
    return None if wiersz is None else _stopa(wiersz)


def stopa_na_dzien(conn: sqlite3.Connection, dzien: date) -> WierszStopy | None:
    wiersz: _SurowaStopa | None = conn.execute(
        f'SELECT {_KOLUMNY_STOPY} FROM {_STOPY} WHERE od <= ? AND COALESCE("do", ?) >= ?',
        (dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _stopa(wiersz)


def wczytaj_stope(conn: sqlite3.Connection, stopa_id: int) -> WierszStopy | None:
    wiersz: _SurowaStopa | None = conn.execute(
        f"SELECT {_KOLUMNY_STOPY} FROM {_STOPY} WHERE id = ?",
        (stopa_id,),
    ).fetchone()
    return None if wiersz is None else _stopa(wiersz)


def wstaw_stope(
    conn: sqlite3.Connection,
    teraz: datetime,
    od: date,
    do: date | None,
    stopa: str,
    podstawa: str,
) -> int:
    naglowek: dict[str, SqlWartosc] = {
        "od": od.isoformat(),
        "do": None if do is None else do.isoformat(),
        "stopa": stopa,
        "podstawa": podstawa,
    }
    return dodaj_zapis(conn, _STOPY, naglowek, teraz=teraz)


def zmien_stope(
    conn: sqlite3.Connection,
    stopa_id: int,
    od: date,
    do: date | None,
    stopa: str,
    podstawa: str,
) -> None:
    _aktualizuj(
        conn,
        _STOPY,
        stopa_id,
        {
            "od": od.isoformat(),
            "do": None if do is None else do.isoformat(),
            "stopa": stopa,
            "podstawa": podstawa,
        },
    )


def zamknij_stope(conn: sqlite3.Connection, stopa_id: int, ostatni_dzien: date) -> None:
    _aktualizuj(conn, _STOPY, stopa_id, {"do": ostatni_dzien.isoformat()})


def _aktualizuj(conn: sqlite3.Connection, tabela: str, wiersz_id: int, wartosci: dict[str, SqlWartosc]) -> None:
    ustawienia = ", ".join(f'"{kolumna}" = ?' for kolumna in wartosci)
    kursor = conn.execute(
        f"UPDATE {tabela} SET {ustawienia} WHERE id = ?",
        (*wartosci.values(), wiersz_id),
    )
    if kursor.rowcount != 1:
        raise ValueError(f"Tabela {tabela}: brak wiersza {wiersz_id}.")


def _status(wiersz: _SurowyStatus) -> WierszStatusu:
    (id_, osoba_id, rodzaj, od, do, wartosc, podstawa, wycofany_nr) = wiersz
    return WierszStatusu(id_, osoba_id, rodzaj, od, do, wartosc, podstawa, wycofany_nr)


def _stopa(wiersz: _SurowaStopa) -> WierszStopy:
    (id_, od, do, stopa, podstawa) = wiersz
    return WierszStopy(id_, od, do, stopa, podstawa)
