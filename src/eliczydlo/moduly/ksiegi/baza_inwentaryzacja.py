"""Tabele inwentaryzacji: nagłówek spisu, pozycje, dzień poprzedniej czynnej inwentaryzacji i storna.

Zapisy i storna pisze usługa przez `silnik.baza.zapis`, a ten moduł tylko czyta.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.silnik.baza.odczyt import sql_czynne

type _SurowyNaglowek = tuple[int, int, str, str, str, str, int | None, str | None]
type _SurowaPozycja = tuple[int, int, str, str, str, str, str, str, int, int, int, int, str | None]


@dataclass(frozen=True, slots=True)
class WierszNaglowka:
    id: int
    okres_obrotowy_id: int
    powod: str
    dzien: date
    osoba: str
    rodzaj_zapisu: str
    koryguje_id: int | None
    powod_korekty: str | None


@dataclass(frozen=True, slots=True)
class WierszPozycji:
    id: int
    inwentaryzacja_id: int
    rodzaj: str
    metoda: str
    opis: str
    konto: str
    strona: str
    data_spisu: date
    stan_stwierdzony_gr: int
    zwiekszenia_gr: int
    zmniejszenia_gr: int
    stan_ksiegowy_gr: int
    wyjasnienie: str | None


# Kolumny w kolejności `WierszNaglowka`.
_NAGLOWEK = "id, okres_obrotowy_id, powod, dzien, osoba, rodzaj_zapisu, koryguje_id, powod_korekty"
# Kolumny w kolejności `WierszPozycji`, z aliasem `p` tabeli pozycji.
_POZYCJA = (
    "p.id, p.inwentaryzacja_id, p.rodzaj, p.metoda, p.opis, p.konto, p.strona, p.data_spisu, "
    "p.stan_stwierdzony_gr, p.zwiekszenia_gr, p.zmniejszenia_gr, p.stan_ksiegowy_gr, p.wyjasnienie"
)


def naglowek(conn: sqlite3.Connection, inwentaryzacja_id: int) -> WierszNaglowka | None:
    wiersz: _SurowyNaglowek | None = conn.execute(
        f"SELECT {_NAGLOWEK} FROM inwentaryzacja WHERE id = ?", (inwentaryzacja_id,)
    ).fetchone()
    return None if wiersz is None else _naglowek(wiersz)


def ostatnie_storno(conn: sqlite3.Connection, okres_id: int, powod: str) -> WierszNaglowka | None:
    # Najnowsze storno spisu tego powodu: jego `koryguje_id` wskazuje spis, który poprawia kolejny zapis.
    wiersz: _SurowyNaglowek | None = conn.execute(
        f"SELECT {_NAGLOWEK} FROM inwentaryzacja "
        "WHERE okres_obrotowy_id = ? AND powod = ? AND rodzaj_zapisu = 'storno' ORDER BY id DESC LIMIT 1",
        (okres_id, powod),
    ).fetchone()
    return None if wiersz is None else _naglowek(wiersz)


def storno_dla(conn: sqlite3.Connection, inwentaryzacja_id: int) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM inwentaryzacja WHERE koryguje_id = ? AND rodzaj_zapisu = 'storno'", (inwentaryzacja_id,)
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])


def pozycje(conn: sqlite3.Connection, inwentaryzacja_id: int) -> tuple[WierszPozycji, ...]:
    wiersze: list[_SurowaPozycja] = conn.execute(
        f"SELECT {_POZYCJA} FROM inwentaryzacja_pozycja AS p WHERE p.inwentaryzacja_id = ? ORDER BY p.id",
        (inwentaryzacja_id,),
    ).fetchall()
    return tuple(_pozycja(wiersz) for wiersz in wiersze)


def pozycja(conn: sqlite3.Connection, pozycja_id: int) -> WierszPozycji | None:
    wiersz: _SurowaPozycja | None = conn.execute(
        f"SELECT {_POZYCJA} FROM inwentaryzacja_pozycja AS p WHERE p.id = ?", (pozycja_id,)
    ).fetchone()
    return None if wiersz is None else _pozycja(wiersz)


def ostatni_dzien(conn: sqlite3.Connection, rodzaj: str) -> date | None:
    # Dzień ustalenia stanu z czynnej inwentaryzacji. Spis, który został wystornowany, ani jego storno się nie liczą,
    # więc wystornowany spis nie skraca terminu następnego.
    wiersz: tuple[str | None] = conn.execute(
        "SELECT MAX(i.dzien) FROM " + sql_czynne("inwentaryzacja") + " AS i "
        "JOIN " + sql_czynne("inwentaryzacja_pozycja") + " AS p ON p.inwentaryzacja_id = i.id "
        "WHERE p.rodzaj = ? AND i.rodzaj_zapisu <> 'storno' "
        "AND NOT EXISTS (SELECT 1 FROM inwentaryzacja AS s WHERE s.koryguje_id = i.id AND s.rodzaj_zapisu = 'storno')",
        (rodzaj,),
    ).fetchone()
    return None if wiersz[0] is None else date.fromisoformat(wiersz[0])


def _naglowek(w: _SurowyNaglowek) -> WierszNaglowka:
    return WierszNaglowka(
        id=w[0],
        okres_obrotowy_id=w[1],
        powod=w[2],
        dzien=date.fromisoformat(w[3]),
        osoba=w[4],
        rodzaj_zapisu=w[5],
        koryguje_id=w[6],
        powod_korekty=w[7],
    )


def _pozycja(w: _SurowaPozycja) -> WierszPozycji:
    return WierszPozycji(
        id=w[0],
        inwentaryzacja_id=w[1],
        rodzaj=w[2],
        metoda=w[3],
        opis=w[4],
        konto=w[5],
        strona=w[6],
        data_spisu=date.fromisoformat(w[7]),
        stan_stwierdzony_gr=w[8],
        zwiekszenia_gr=w[9],
        zmniejszenia_gr=w[10],
        stan_ksiegowy_gr=w[11],
        wyjasnienie=w[12],
    )
