"""SQL zapisów rdzenia: oświadczenia, kwoty wpisane, wpłaty i ustawienia.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Odczyty
zwracają wszystkie wiersze, a filtry po rodzaju, osobie i okresie robi usługa.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana, Oswiadczenie, RodzajZapisu, Wplata
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis, stornuj
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

# Czynny wiersz decyzji to taki, którego nie cofnięto. Cofnięcie jest osobnym wierszem.
_CZYNNE_OSWIADCZENIA = "o.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM oswiadczenie AS c WHERE c.cofa_id = o.id)"
_CZYNNE_KWOTY = "o.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM kwota_wpisana AS c WHERE c.cofa_id = o.id)"

type _WierszOswiadczenia = tuple[
    int, str, str, str, str | None, int | None, str, str | None
]
type _WierszKwoty = tuple[str, int, str, str, str, int | None, int, str | None]
type _WierszWplaty = tuple[
    int, str, str, str, int, str | None, int | None, int | None, str, int | None
]

_KOLUMNY_WPLATY = (
    "w.id, w.rodzaj, w.data, w.okres, w.kwota_gr, w.uwagi, w.dokument_id, w.osoba_id, w.rodzaj_zapisu, w.koryguje_id"
)


def wstaw_oswiadczenie(
    conn: sqlite3.Connection,
    teraz: datetime,
    rodzaj: str,
    kod: str,
    okres: Okres,
    wartosc: str,
    data_oswiadczenia: date | None,
    osoba_id: int | None,
) -> int:
    return dodaj_zapis(
        conn,
        "oswiadczenie",
        {
            "rodzaj": rodzaj,
            "kod": kod,
            "od": okres.od.isoformat(),
            "do": okres.do.isoformat(),
            "osoba_id": osoba_id,
            "wartosc": wartosc,
            "data_oswiadczenia": None if data_oswiadczenia is None else data_oswiadczenia.isoformat(),
        },
        teraz=teraz,
    )


def oswiadczenia_czynne(conn: sqlite3.Connection) -> tuple[Oswiadczenie, ...]:
    wiersze: list[_WierszOswiadczenia] = conn.execute(
        "SELECT o.id, o.rodzaj, o.kod, o.od, o.\"do\", o.osoba_id, o.wartosc, o.data_oswiadczenia "
        f"FROM oswiadczenie AS o WHERE {_CZYNNE_OSWIADCZENIA} ORDER BY o.od, o.id"
    ).fetchall()
    return tuple(_oswiadczenie(wiersz) for wiersz in wiersze)


def wstaw_kwote(
    conn: sqlite3.Connection,
    teraz: datetime,
    rodzaj: str,
    kod: str,
    okres: Okres,
    kwota_gr: int,
    zrodlo: str,
    osoba_id: int | None,
) -> int:
    return dodaj_zapis(
        conn,
        "kwota_wpisana",
        {
            "rodzaj": rodzaj,
            "kod": kod,
            "od": okres.od.isoformat(),
            "do": okres.do.isoformat(),
            "osoba_id": osoba_id,
            "kwota_gr": kwota_gr,
            "zrodlo": zrodlo,
        },
        teraz=teraz,
    )


def kwoty_czynne(conn: sqlite3.Connection) -> tuple[tuple[str, KwotaWpisana], ...]:
    """Pary (rodzaj, kwota). Rodzaju nie ma w `KwotaWpisana`, a lista wpisów go potrzebuje."""
    wiersze: list[_WierszKwoty] = conn.execute(
        "SELECT o.rodzaj, o.id, o.kod, o.od, o.\"do\", o.osoba_id, o.kwota_gr, o.zrodlo "
        f"FROM kwota_wpisana AS o WHERE {_CZYNNE_KWOTY} ORDER BY o.od, o.id"
    ).fetchall()
    return tuple(
        (
            rodzaj,
            KwotaWpisana(
                id=id_,
                kod=kod,
                okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
                osoba_id=osoba_id,
                kwota=z_groszy(kwota_gr),
                zrodlo=zrodlo,
            ),
        )
        for rodzaj, id_, kod, od, do, osoba_id, kwota_gr, zrodlo in wiersze
    )


def wplaty_wiersze(conn: sqlite3.Connection) -> tuple[Wplata, ...]:
    """Wszystkie wiersze wpłat, pierwotne, storna i poprawki, po dacie i numerze."""
    wiersze: list[_WierszWplaty] = conn.execute(
        f"SELECT {_KOLUMNY_WPLATY} FROM wplata AS w ORDER BY w.data, w.id"
    ).fetchall()
    return tuple(_wplata(wiersz) for wiersz in wiersze)


def wplata_wiersz(conn: sqlite3.Connection, wplata_id: int) -> Wplata | None:
    wiersz: _WierszWplaty | None = conn.execute(
        f"SELECT {_KOLUMNY_WPLATY} FROM wplata AS w WHERE w.id = ?", (wplata_id,)
    ).fetchone()
    return None if wiersz is None else _wplata(wiersz)


def wstaw_wplate(
    conn: sqlite3.Connection,
    teraz: datetime,
    rodzaj: str,
    data: date,
    okres: str,
    kwota_gr: int,
    uwagi: str | None,
    dokument_id: int | None,
    osoba_id: int | None,
) -> int:
    return dodaj_zapis(
        conn,
        "wplata",
        {
            "rodzaj": rodzaj,
            "data": data.isoformat(),
            "okres": okres,
            "kwota_gr": kwota_gr,
            "uwagi": uwagi,
            "dokument_id": dokument_id,
            "osoba_id": osoba_id,
            "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        },
        teraz=teraz,
    )


def stornuj_wplate(conn: sqlite3.Connection, teraz: datetime, wplata_id: int, powod: str) -> int:
    """Storno z datą i okresem oryginału. Drugie storno odrzuca baza, a nie usługa."""
    oryginal = wplata_wiersz(conn, wplata_id)
    if oryginal is None:
        raise ValueError(f"Wpłata {wplata_id} nie istnieje, nie ma czego stornować.")
    return stornuj(
        conn,
        "wplata",
        wplata_id,
        naglowek={"data": oryginal.data.isoformat(), "okres": oryginal.okres},
        powod=powod,
        teraz=teraz,
    )


def cofnij_wiersz(
    conn: sqlite3.Connection, tabela: str, wiersz_id: int, powod: str, teraz: datetime
) -> int:
    return cofnij(conn, tabela, wiersz_id, powod=powod, teraz=teraz)


def zmien_ustawienie(
    conn: sqlite3.Connection, teraz: datetime, klucz: str, wartosc: str, od: date
) -> int:
    return zmien_od(conn, "ustawienie", od, {"wartosc": wartosc}, {"klucz": klucz}, teraz=teraz)


def wartosc_ustawienia(conn: sqlite3.Connection, klucz: str, dzien: date) -> str | None:
    wiersz = na_dzien(conn, "ustawienie", dzien, {"klucz": klucz})
    return None if wiersz is None else str(wiersz["wartosc"])


def zakoncz_ustawienie(conn: sqlite3.Connection, klucz: str, dzien: date) -> tuple[int, str, date]:
    """Kończy okno obejmujące dzień; ten dzień jeszcze należy do okna. Zwraca numer, wartość i początek."""
    wiersz = na_dzien(conn, "ustawienie", dzien, {"klucz": klucz})
    if wiersz is None:
        raise ValueError(f"Ustawienie {klucz} nie obowiązuje {dzien.isoformat()}, nie ma czego zakończyć.")
    wiersz_id = int(wiersz["id"])
    conn.execute('UPDATE ustawienie SET "do" = ? WHERE id = ?', (dzien.isoformat(), wiersz_id))
    return wiersz_id, str(wiersz["wartosc"]), date.fromisoformat(str(wiersz["od"]))


def _oswiadczenie(wiersz: _WierszOswiadczenia) -> Oswiadczenie:
    id_, rodzaj, kod, od, do, osoba_id, wartosc, data_oswiadczenia = wiersz
    return Oswiadczenie(
        id=id_,
        rodzaj=rodzaj,
        kod=kod,
        od=date.fromisoformat(od),
        do=None if do is None else date.fromisoformat(do),
        osoba_id=osoba_id,
        wartosc=wartosc,
        data_oswiadczenia=None if data_oswiadczenia is None else date.fromisoformat(data_oswiadczenia),
    )


def _wplata(wiersz: _WierszWplaty) -> Wplata:
    id_, rodzaj, data, okres, kwota_gr, uwagi, dokument_id, osoba_id, rodzaj_zapisu, koryguje_id = wiersz
    return Wplata(
        id=id_,
        rodzaj=rodzaj,
        data=date.fromisoformat(data),
        okres=okres,
        kwota=z_groszy(kwota_gr),
        uwagi=uwagi,
        dokument_id=dokument_id,
        osoba_id=osoba_id,
        rodzaj_zapisu=RodzajZapisu(rodzaj_zapisu),
        koryguje_id=koryguje_id,
    )
