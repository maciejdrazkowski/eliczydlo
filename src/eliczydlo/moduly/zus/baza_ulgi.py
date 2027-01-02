"""SQL ulg składkowych: odczyt, dopisanie i wycofanie wierszy `ulga_skladkowa`. Wiersze nie usuwa się, tylko wycofuje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.zus.dane_kartoteka import RodzajUlgi
from eliczydlo.moduly.zus.dane_ulgi import WierszUlgi
from eliczydlo.silnik.baza.chwila import chwila_utc

_BEZ_KONCA = "9999-12-31"
_KOLUMNY = (
    'id, okres_ubezpieczenia_id, rodzaj, od, "do", liczona_od, '
    "pierwsza_dzialalnosc, koniec_poprzedniej, byly_pracodawca, rolnik_art_5a"
)

type _Surowy = tuple[
    int, int, str, str, str | None, str | None, int | None, str | None, int | None, int | None
]


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _flaga(wartosc: int | None) -> bool | None:
    # Brak odpowiedzi zapisuje się jako NULL, odpowiedź jako 0 albo 1.
    return None if wartosc is None else wartosc == 1


def _bit(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _wiersz(surowy: _Surowy) -> WierszUlgi:
    id_, okres_id, rodzaj, od, do, liczona_od, pierwsza, koniec, byly, rolnik = surowy
    return WierszUlgi(
        id=id_,
        okres_id=okres_id,
        rodzaj=RodzajUlgi(rodzaj),
        od=date.fromisoformat(od),
        do=_data(do),
        liczona_od=_data(liczona_od),
        pierwsza_dzialalnosc=_flaga(pierwsza),
        koniec_poprzedniej=_data(koniec),
        byly_pracodawca=_flaga(byly),
        rolnik_art_5a=_flaga(rolnik),
    )


def wczytaj(conn: sqlite3.Connection, ulga_id: int) -> WierszUlgi | None:
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM ulga_skladkowa WHERE id = ?", (ulga_id,)
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def aktywne_okresu(conn: sqlite3.Connection, okres_id: int) -> tuple[WierszUlgi, ...]:
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? AND wycofano IS NULL ORDER BY od, id",
        (okres_id,),
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def ostatnia(conn: sqlite3.Connection, osoba_id: int, rodzaj: RodzajUlgi, dzien: date) -> WierszUlgi | None:
    # Ulgę liczy się z najnowszego wiersza tego rodzaju, który zaczął się przed badanym dniem.
    surowy: _Surowy | None = conn.execute(
        "SELECT u.id, u.okres_ubezpieczenia_id, u.rodzaj, u.od, u.\"do\", u.liczona_od, u.pierwsza_dzialalnosc, "
        "u.koniec_poprzedniej, u.byly_pracodawca, u.rolnik_art_5a "
        "FROM ulga_skladkowa u JOIN okres_ubezpieczenia o ON o.id = u.okres_ubezpieczenia_id "
        "WHERE o.osoba_id = ? AND u.rodzaj = ? AND u.wycofano IS NULL AND o.wycofano IS NULL AND u.od <= ? "
        "ORDER BY u.od DESC, u.id DESC LIMIT 1",
        (osoba_id, rodzaj.value, dzien.isoformat()),
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def nakladajace(
    conn: sqlite3.Connection, okres_id: int, rodzaj: RodzajUlgi, od: date, do: date, pomin_id: int | None
) -> tuple[WierszUlgi, ...]:
    wiersze: list[_Surowy] = conn.execute(
        f'SELECT {_KOLUMNY} FROM ulga_skladkowa WHERE okres_ubezpieczenia_id = ? AND rodzaj = ? '
        'AND wycofano IS NULL AND id IS NOT ? AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY od, id',
        (okres_id, rodzaj.value, pomin_id, do.isoformat(), _BEZ_KONCA, od.isoformat()),
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def dodaj(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    rodzaj: RodzajUlgi,
    od: date,
    do: date | None,
    podstawa_prawna: str,
    liczona_od: date,
    pierwsza: bool | None,
    koniec: date | None,
    byly: bool | None,
    rolnik: bool | None,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        'INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, od, "do", podstawa_prawna, liczona_od, '
        "pierwsza_dzialalnosc, koniec_poprzedniej, byly_pracodawca, rolnik_art_5a, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            okres_id,
            rodzaj.value,
            od.isoformat(),
            None if do is None else do.isoformat(),
            podstawa_prawna,
            liczona_od.isoformat(),
            _bit(pierwsza),
            None if koniec is None else koniec.isoformat(),
            _bit(byly),
            _bit(rolnik),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wycofaj(conn: sqlite3.Connection, ulga_id: int, teraz: datetime) -> None:
    # Poprawka zaznacza stary wiersz datą wycofania, zamiast go usuwać.
    conn.execute(
        "UPDATE ulga_skladkowa SET wycofano = ? WHERE id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), ulga_id),
    )
