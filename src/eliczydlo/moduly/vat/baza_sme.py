"""SQL okien procedur (SME, OSS, IOSS): okno numeru i okna państw. Bez reguł i bez dziennika.

Nakładanie okien pilnują wyzwalacze z migracji. Funkcje działają w transakcji, którą otwiera wołający.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od

TABELA = "vat_procedura"
TABELA_PANSTWA = "vat_procedura_panstwo"


@dataclass(frozen=True, slots=True)
class OknoProcedury:
    id: int
    procedura: str
    numer: str | None
    uprzednie_powiadomienie: date | None
    od: date
    do: date | None


@dataclass(frozen=True, slots=True)
class OknoPanstwa:
    id: int
    procedura_id: int
    panstwo: str
    od: date
    do: date | None


_KOLUMNY_OKNA = 'id, procedura, numer, uprzednie_powiadomienie, od, "do"'
_KOLUMNY_PANSTWA = 'id, procedura_id, panstwo, od, "do"'


def _tekst(wartosc: object) -> str | None:
    # SQLite zwraca kolumny TEXT jako napisy albo NULL. Inny typ to błąd bazy, nie dane użytkownika.
    if wartosc is None or isinstance(wartosc, str):
        return wartosc
    raise ValueError("Kolumna tekstowa z innym typem to błąd bazy.")


def _data(wartosc: object) -> date | None:
    tekst = _tekst(wartosc)
    return None if tekst is None else date.fromisoformat(tekst)


def _okno(wiersz: tuple[object, ...]) -> OknoProcedury:
    id_, procedura, numer, uprzednie, od, do = wiersz
    procedura_tekst = _tekst(procedura)
    od_data = _data(od)
    if not isinstance(id_, int) or procedura_tekst is None or od_data is None:
        raise ValueError("Okno procedury bez numeru, procedury albo dnia początku to błąd bazy.")
    return OknoProcedury(
        id=id_,
        procedura=procedura_tekst,
        numer=_tekst(numer),
        uprzednie_powiadomienie=_data(uprzednie),
        od=od_data,
        do=_data(do),
    )


def _panstwo(wiersz: tuple[object, ...]) -> OknoPanstwa:
    id_, procedura_id, panstwo, od, do = wiersz
    panstwo_tekst = _tekst(panstwo)
    od_data = _data(od)
    if not isinstance(id_, int) or not isinstance(procedura_id, int) or panstwo_tekst is None or od_data is None:
        raise ValueError("Okno państwa bez numeru, kodu albo dnia początku to błąd bazy.")
    return OknoPanstwa(id=id_, procedura_id=procedura_id, panstwo=panstwo_tekst, od=od_data, do=_data(do))


def okno_na_dzien(conn: sqlite3.Connection, procedura: Procedura, dzien: date) -> OknoProcedury | None:
    wiersz = na_dzien(conn, TABELA, dzien, {"procedura": procedura.value})
    if wiersz is None:
        return None
    return _okno(tuple(wiersz[kolumna] for kolumna in ("id", "procedura", "numer", "uprzednie_powiadomienie", "od", "do")))


def okna(conn: sqlite3.Connection, procedura: Procedura) -> tuple[OknoProcedury, ...]:
    wiersze: list[tuple[object, ...]] = conn.execute(
        f"SELECT {_KOLUMNY_OKNA} FROM {TABELA} WHERE procedura = ? ORDER BY od, id", (procedura.value,)
    ).fetchall()
    return tuple(_okno(wiersz) for wiersz in wiersze)


def panstwa_na_dzien(conn: sqlite3.Connection, procedura_id: int, dzien: date) -> tuple[OknoPanstwa, ...]:
    wiersze: list[tuple[object, ...]] = conn.execute(
        f'SELECT {_KOLUMNY_PANSTWA} FROM {TABELA_PANSTWA} WHERE procedura_id = ? AND od <= ? '
        'AND COALESCE("do", \'9999-12-31\') >= ? ORDER BY panstwo',
        (procedura_id, dzien.isoformat(), dzien.isoformat()),
    ).fetchall()
    return tuple(_panstwo(wiersz) for wiersz in wiersze)


def panstwa(conn: sqlite3.Connection, procedura_id: int) -> tuple[OknoPanstwa, ...]:
    wiersze: list[tuple[object, ...]] = conn.execute(
        f"SELECT {_KOLUMNY_PANSTWA} FROM {TABELA_PANSTWA} WHERE procedura_id = ? ORDER BY panstwo, od",
        (procedura_id,),
    ).fetchall()
    return tuple(_panstwo(wiersz) for wiersz in wiersze)


def nowe_okno(
    conn: sqlite3.Connection,
    procedura: Procedura,
    od: date,
    wartosci: dict[str, SqlWartosc],
    *,
    teraz: datetime,
) -> int:
    return zmien_od(conn, TABELA, od, wartosci, {"procedura": procedura.value}, teraz=teraz)


def wstaw_panstwo(conn: sqlite3.Connection, procedura_id: int, panstwo: str, od: date, teraz: datetime) -> int:
    kursor = conn.execute(
        f'INSERT INTO {TABELA_PANSTWA} (procedura_id, panstwo, od, "do", utworzono) VALUES (?, ?, ?, NULL, ?)',
        (procedura_id, panstwo, od.isoformat(), chwila_utc(teraz)),
    )
    wiersz_id = kursor.lastrowid
    if wiersz_id is None:
        raise RuntimeError(f"Wstawienie do {TABELA_PANSTWA} nie oddało numeru wiersza.")
    return wiersz_id


def zakoncz(conn: sqlite3.Connection, procedura: Procedura, ostatni_dzien: date) -> None:
    # Koniec dostaje okno procedury i wszystkie jej okna państw, które jeszcze nie mają końca.
    conn.execute(
        f'UPDATE {TABELA} SET "do" = ? WHERE procedura = ? AND "do" IS NULL',
        (ostatni_dzien.isoformat(), procedura.value),
    )
    conn.execute(
        f'UPDATE {TABELA_PANSTWA} SET "do" = ? WHERE "do" IS NULL AND procedura_id IN '
        f"(SELECT id FROM {TABELA} WHERE procedura = ?)",
        (ostatni_dzien.isoformat(), procedura.value),
    )
