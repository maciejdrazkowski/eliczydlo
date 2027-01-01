"""SQL zdarzeń podmiotu, złożeń i deklaracji.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Kwoty idą do bazy w groszach.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_zlozenia import (
    Deklaracja,
    FormaUmowy,
    KanalZlozenia,
    NoweZdarzenie,
    NoweZlozenie,
    RodzajZdarzenia,
    StatusZlozenia,
    ZrodloZlozenia,
    Zdarzenie,
    Zlozenie,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import WARSZAWA

# Czynny wiersz to taki, którego nie cofnięto. Cofnięcie jest osobnym wierszem z `cofa_id`.
_CZYNNE_ZDARZENIA = (
    "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zdarzenie_podmiotu AS c WHERE c.cofa_id = z.id)"
)
_CZYNNE_ZLOZENIA = "z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zlozenie AS c WHERE c.cofa_id = z.id)"

# Dzień złożenia deklaracji: wcześniejsze z czynnego, nieodrzuconego złożenia i przyjętej wysyłki.
# Oba zapisy mają chwilę w tym samym formacie UTC, więc MIN wybiera wcześniejszą chwilę.
_ZLOZONO_DEKLARACJI = """
SELECT MIN(x.chwila) FROM (
    SELECT z.zlozono AS chwila FROM zlozenie AS z
    WHERE z.deklaracja_id = d.id AND z.status <> 'odrzucone'
      AND z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zlozenie AS c WHERE c.cofa_id = z.id)
    UNION ALL
    SELECT w.zakonczono AS chwila FROM wysylka AS w
    WHERE w.deklaracja_id = d.id AND w.wynik = 'przyjete'
) AS x
"""

type _WierszZdarzenia = tuple[int, str, str, str | None, int | None, int | None, int | None, str | None]
type _WierszZlozenia = tuple[
    int, str, str, str | None, str, str, str, str | None, int | None, int | None, int | None, int | None, str | None
]
type _WierszDeklaracji = tuple[
    int,
    str,
    str,
    str,
    int | None,
    int,
    int | None,
    str | None,
    str | None,
    int | None,
    int | None,
    str | None,
    str | None,
]

_KOLUMNY_ZDARZENIA = "z.id, z.rodzaj, z.data, z.forma, z.kapital_gr, z.udzial_gr, z.oplaty_gr, z.bilans"
_KOLUMNY_ZLOZENIA = (
    "z.id, z.kanal, z.rodzaj, z.okres, z.zlozono, z.status, z.zrodlo, z.identyfikator, "
    "z.numer_dokumentu, z.kwota_gr, z.deklaracja_id, z.osoba_id, z.uwagi"
)


def wstaw_zdarzenie(conn: sqlite3.Connection, teraz: datetime, z: NoweZdarzenie) -> int:
    return dodaj_zapis(
        conn,
        "zdarzenie_podmiotu",
        {
            "rodzaj": z.rodzaj.value,
            "data": z.data.isoformat(),
            "forma": None if z.forma is None else z.forma.value,
            "kapital_gr": _grosze(z.kapital),
            "udzial_gr": _grosze(z.udzial),
            "oplaty_gr": _grosze(z.oplaty),
            "bilans": None if z.bilans is None else z.bilans.isoformat(),
        },
        teraz=teraz,
    )


def zdarzenia_czynne(conn: sqlite3.Connection) -> tuple[Zdarzenie, ...]:
    wiersze: list[_WierszZdarzenia] = conn.execute(
        f"SELECT {_KOLUMNY_ZDARZENIA} FROM zdarzenie_podmiotu AS z WHERE {_CZYNNE_ZDARZENIA} ORDER BY z.data, z.id"
    ).fetchall()
    return tuple(_zdarzenie(wiersz) for wiersz in wiersze)


def zdarzenie_czynne(conn: sqlite3.Connection, zdarzenie_id: int) -> Zdarzenie | None:
    wiersz: _WierszZdarzenia | None = conn.execute(
        f"SELECT {_KOLUMNY_ZDARZENIA} FROM zdarzenie_podmiotu AS z WHERE z.id = ? AND {_CZYNNE_ZDARZENIA}",
        (zdarzenie_id,),
    ).fetchone()
    return None if wiersz is None else _zdarzenie(wiersz)


def cofnij_zdarzenie(conn: sqlite3.Connection, teraz: datetime, zdarzenie_id: int, powod: str) -> int:
    return cofnij(conn, "zdarzenie_podmiotu", zdarzenie_id, powod=powod, teraz=teraz)


def wstaw_zlozenie(conn: sqlite3.Connection, teraz: datetime, z: NoweZlozenie) -> int:
    return dodaj_zapis(
        conn,
        "zlozenie",
        {
            "kanal": z.kanal.value,
            "rodzaj": z.rodzaj,
            "okres": z.okres,
            "zlozono": chwila_utc(z.zlozono),
            "status": z.status.value,
            "zrodlo": z.zrodlo.value,
            "identyfikator": z.identyfikator,
            "numer_dokumentu": z.numer_dokumentu,
            "kwota_gr": _grosze(z.kwota),
            "deklaracja_id": z.deklaracja_id,
            "osoba_id": z.osoba_id,
            "uwagi": z.uwagi,
        },
        teraz=teraz,
    )


def zlozenia_czynne(conn: sqlite3.Connection) -> tuple[Zlozenie, ...]:
    wiersze: list[_WierszZlozenia] = conn.execute(
        f"SELECT {_KOLUMNY_ZLOZENIA} FROM zlozenie AS z WHERE {_CZYNNE_ZLOZENIA} ORDER BY z.zlozono, z.id"
    ).fetchall()
    return tuple(_zlozenie(wiersz) for wiersz in wiersze)


def zlozenie_czynne(conn: sqlite3.Connection, zlozenie_id: int) -> Zlozenie | None:
    wiersz: _WierszZlozenia | None = conn.execute(
        f"SELECT {_KOLUMNY_ZLOZENIA} FROM zlozenie AS z WHERE z.id = ? AND {_CZYNNE_ZLOZENIA}",
        (zlozenie_id,),
    ).fetchone()
    return None if wiersz is None else _zlozenie(wiersz)


def cofnij_zlozenie(conn: sqlite3.Connection, teraz: datetime, zlozenie_id: int, powod: str) -> int:
    return cofnij(conn, "zlozenie", zlozenie_id, powod=powod, teraz=teraz)


def wstaw_deklaracje(
    conn: sqlite3.Connection,
    teraz: datetime,
    rodzaj: str,
    okres: Okres,
    osoba_id: int | None,
    numer_korekty: int,
    koryguje_id: int | None,
    powod_korekty: str | None,
    schemat: str,
    obliczenie_id: int,
    plik_id: int,
) -> int:
    # Wiersz wstawia się bez `zatwierdzono`, bo wydanie zatwierdza go dopiero po pozycjach. `dodaj_zapis`
    # zatwierdziłby dokument od razu, więc tu jest osobny INSERT.
    kursor = conn.execute(
        'INSERT INTO deklaracja (rodzaj, od, "do", osoba_id, numer_korekty, koryguje_id, powod_korekty, '
        "schemat, obliczenie_id, plik_id, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rodzaj,
            okres.od.isoformat(),
            okres.do.isoformat(),
            osoba_id,
            numer_korekty,
            koryguje_id,
            powod_korekty,
            schemat,
            obliczenie_id,
            plik_id,
            chwila_utc(teraz),
        ),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru wstawionej deklaracji.")
    return kursor.lastrowid


def zatwierdz_deklaracje(conn: sqlite3.Connection, teraz: datetime, deklaracja_id: int) -> None:
    conn.execute(
        "UPDATE deklaracja SET zatwierdzono = ? WHERE id = ?",
        (chwila_utc(teraz), deklaracja_id),
    )


def numer_korekty(conn: sqlite3.Connection, deklaracja_id: int) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT numer_korekty FROM deklaracja WHERE id = ?", (deklaracja_id,)
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def deklaracje_wydane(
    conn: sqlite3.Connection, rodzaj: str, okres: Okres | None, osoba_id: int | None
) -> tuple[Deklaracja, ...]:
    """Wydane wersje deklaracji, rosnąco po numerze korekty i numerze wiersza."""
    sql = (
        f'SELECT d.id, d.rodzaj, d.od, d."do", d.osoba_id, d.numer_korekty, d.koryguje_id, d.powod_korekty, '
        f"d.schemat, d.obliczenie_id, d.plik_id, d.zatwierdzono, ({_ZLOZONO_DEKLARACJI}) "
        "FROM deklaracja AS d WHERE d.rodzaj = ? AND d.zatwierdzono IS NOT NULL AND d.osoba_id IS ?"
    )
    parametry: list[str | int | None] = [rodzaj, osoba_id]
    if okres is not None:
        sql += ' AND d.od = ? AND d."do" = ?'
        parametry.extend([okres.od.isoformat(), okres.do.isoformat()])
    sql += " ORDER BY d.numer_korekty, d.id"
    wiersze: list[_WierszDeklaracji] = conn.execute(sql, tuple(parametry)).fetchall()
    return tuple(_deklaracja(wiersz) for wiersz in wiersze)


def _grosze(kwota: Decimal | None) -> int | None:
    return None if kwota is None else na_grosze(kwota)


def _zdarzenie(wiersz: _WierszZdarzenia) -> Zdarzenie:
    id_, rodzaj, data, forma, kapital_gr, udzial_gr, oplaty_gr, bilans = wiersz
    return Zdarzenie(
        id=id_,
        rodzaj=RodzajZdarzenia(rodzaj),
        data=date.fromisoformat(data),
        forma=None if forma is None else FormaUmowy(forma),
        kapital=None if kapital_gr is None else z_groszy(kapital_gr),
        udzial=None if udzial_gr is None else z_groszy(udzial_gr),
        oplaty=None if oplaty_gr is None else z_groszy(oplaty_gr),
        bilans=None if bilans is None else date.fromisoformat(bilans),
    )


def _zlozenie(wiersz: _WierszZlozenia) -> Zlozenie:
    (
        id_,
        kanal,
        rodzaj,
        okres,
        zlozono,
        status,
        zrodlo,
        identyfikator,
        numer_dokumentu,
        kwota_gr,
        deklaracja_id,
        osoba_id,
        uwagi,
    ) = wiersz
    return Zlozenie(
        id=id_,
        kanal=KanalZlozenia(kanal),
        rodzaj=rodzaj,
        okres=okres,
        zlozono=datetime.fromisoformat(zlozono),
        status=StatusZlozenia(status),
        zrodlo=ZrodloZlozenia(zrodlo),
        identyfikator=identyfikator,
        numer_dokumentu=numer_dokumentu,
        kwota=None if kwota_gr is None else z_groszy(kwota_gr),
        deklaracja_id=deklaracja_id,
        osoba_id=osoba_id,
        uwagi=uwagi,
    )


def _deklaracja(wiersz: _WierszDeklaracji) -> Deklaracja:
    (
        id_,
        rodzaj,
        od,
        do,
        osoba_id,
        numer,
        koryguje_id,
        powod_korekty,
        schemat,
        obliczenie_id,
        plik_id,
        zatwierdzono,
        zlozono,
    ) = wiersz
    return Deklaracja(
        id=id_,
        rodzaj=rodzaj,
        okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
        osoba_id=osoba_id,
        numer_korekty=numer,
        koryguje_id=koryguje_id,
        powod_korekty=powod_korekty,
        schemat=schemat,
        obliczenie_id=obliczenie_id,
        plik_id=plik_id,
        zatwierdzono=None if zatwierdzono is None else datetime.fromisoformat(zatwierdzono),
        zlozono=None if zlozono is None else datetime.fromisoformat(zlozono).astimezone(WARSZAWA).date(),
    )
