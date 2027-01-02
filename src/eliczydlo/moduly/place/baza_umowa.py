"""SQL umów płacowych: okna z wspólnym `umowa_nr` i zakres składek przypięty do okna. Reguł tu nie ma, sprawdza je usługa.

Odczyty biorą okna w kolejności dat. Nowe okno tej samej umowy idzie przez `zmien_od`, które przycina poprzednie
okno dniem wcześniej, więc tabela nigdy nie ma dwóch okien tej samej umowy na ten sam dzień.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.okres import Okres

_TABELA = "umowa_placowa"
_ZAKRES = "zakres_skladek"
_KONIEC_SWIATA = "9999-12-31"
_KOLUMNY = (
    'id, umowa_nr, osoba_id, rodzaj, od, "do", wynagradzany, kup, pit2, pit2_platnikow, wniosek_31c, '
    "oswiadczenie_innego_tytulu, oswiadczenie_data, zarzad_inny_platnik, wymiar_licznik, wymiar_mianownik, "
    "norma_dobowa, dzielo_na_rzecz_pracodawcy, zwolnienie_fp, zwolnienie_fp_data, naleznosc_umowy_gr, "
    "naleznosc_nieokreslona, dzialalnosc_oswiadczenie_data"
)

type _SurowyOkno = tuple[
    int, int, int, str, str, str | None, int, str, int, int | None, int, str | None, str | None, int | None,
    int | None, int | None, str | None, int | None, str | None, str | None, int | None, int, str | None,
]


@dataclass(frozen=True, slots=True)
class WierszOkna:
    """Okno w postaci z bazy: daty jako tekst, liczby jako liczby, kolejność jak w `_KOLUMNY`."""

    id: int
    umowa_nr: int
    osoba_id: int
    rodzaj: str
    od: str
    do: str | None
    wynagradzany: int
    kup: str
    pit2: int
    pit2_platnikow: int | None
    wniosek_31c: int
    oswiadczenie_innego_tytulu: str | None
    oswiadczenie_data: str | None
    zarzad_inny_platnik: int | None
    wymiar_licznik: int | None
    wymiar_mianownik: int | None
    norma_dobowa: str | None
    dzielo_na_rzecz_pracodawcy: int | None
    zwolnienie_fp: str | None
    zwolnienie_fp_data: str | None
    naleznosc_umowy_gr: int | None
    naleznosc_nieokreslona: int
    dzialalnosc_oswiadczenie_data: str | None


def nastepny_numer(conn: sqlite3.Connection) -> int:
    # Sekwencja nie ma wiersza, dopóki nic nie wstawiono, więc brak wpisu to zero.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE((SELECT seq FROM sqlite_sequence WHERE name = ?), 0) + 1", (_TABELA,)
    ).fetchone()
    return wiersz[0]


def dodaj_pierwsze_okno(conn: sqlite3.Connection, teraz: datetime, naglowek: Mapping[str, SqlWartosc]) -> int:
    """Pierwsze okno dostaje id równe numerowi umowy, więc klucz obcy z list płac wskazuje je bez zmiany."""
    numer = nastepny_numer(conn)
    wartosci: dict[str, SqlWartosc] = {"id": numer, "umowa_nr": numer, **naglowek, "utworzono": chwila_utc(teraz)}
    _wstaw(conn, wartosci)
    return numer


def zmien_okno(
    conn: sqlite3.Connection,
    teraz: datetime,
    umowa_nr: int,
    od: date,
    wartosci: Mapping[str, SqlWartosc],
) -> int:
    """Nowe warunki od dnia `od`. Zwraca id okna, które od tego dnia obowiązuje."""
    return zmien_od(conn, _TABELA, od, wartosci, {"umowa_nr": umowa_nr}, teraz=teraz)


def okna(conn: sqlite3.Connection, umowa_nr: int) -> tuple[WierszOkna, ...]:
    wiersze: list[_SurowyOkno] = conn.execute(
        f"SELECT {_KOLUMNY} FROM {_TABELA} WHERE umowa_nr = ? ORDER BY od, id", (umowa_nr,)
    ).fetchall()
    return tuple(WierszOkna(*wiersz) for wiersz in wiersze)


def okno_na_dzien(conn: sqlite3.Connection, umowa_nr: int, dzien: date) -> WierszOkna | None:
    wiersz: _SurowyOkno | None = conn.execute(
        f'SELECT {_KOLUMNY} FROM {_TABELA} WHERE umowa_nr = ? AND od <= ? AND COALESCE("do", ?) >= ?',
        (umowa_nr, dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else WierszOkna(*wiersz)


def okna_w_okresie(conn: sqlite3.Connection, okres: Okres, rodzaj: str | None = None) -> tuple[WierszOkna, ...]:
    """Okna nachodzące na okres, bez przycinania, po osobie i dacie. Ograniczenie do rodzaju jest opcjonalne."""
    warunki = 'od <= ? AND COALESCE("do", ?) >= ?'
    parametry: tuple[str, ...] = (okres.do.isoformat(), _KONIEC_SWIATA, okres.od.isoformat())
    if rodzaj is not None:
        warunki = f"{warunki} AND rodzaj = ?"
        parametry = (*parametry, rodzaj)
    wiersze: list[_SurowyOkno] = conn.execute(
        f"SELECT {_KOLUMNY} FROM {_TABELA} WHERE {warunki} ORDER BY osoba_id, od, id", parametry
    ).fetchall()
    return tuple(WierszOkna(*wiersz) for wiersz in wiersze)


def zakres_okna(conn: sqlite3.Connection, okno_id: int) -> tuple[Skladka, ...]:
    wiersze: list[tuple[str]] = conn.execute(
        f"SELECT skladka FROM {_ZAKRES} WHERE umowa_placowa_id = ? AND wycofano IS NULL ORDER BY id", (okno_id,)
    ).fetchall()
    return tuple(Skladka(skladka) for (skladka,) in wiersze)


def ustaw_zakres(conn: sqlite3.Connection, teraz: datetime, okno_id: int, skladki: tuple[Skladka, ...]) -> None:
    # Zakres okna zastępuje się w całości: stary wiersz dostaje datę wycofania, nowe idą obok niego.
    conn.execute(
        f"UPDATE {_ZAKRES} SET wycofano = ? WHERE umowa_placowa_id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), okno_id),
    )
    for skladka in skladki:
        conn.execute(
            f"INSERT INTO {_ZAKRES} (umowa_placowa_id, skladka, utworzono) VALUES (?, ?, ?)",
            (okno_id, skladka.value, chwila_utc(teraz)),
        )


def _wstaw(conn: sqlite3.Connection, wartosci: Mapping[str, SqlWartosc]) -> None:
    kolumny = ", ".join(_cytuj(nazwa) for nazwa in wartosci)
    znaki = ", ".join("?" for _ in wartosci)
    conn.execute(f"INSERT INTO {_TABELA} ({kolumny}) VALUES ({znaki})", tuple(wartosci.values()))


def _cytuj(nazwa: str) -> str:
    # Cudzysłów chroni słowo kluczowe `do`, które jest nazwą kolumny.
    return '"' + nazwa.replace('"', '""') + '"'
