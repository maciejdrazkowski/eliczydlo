"""SQL zdarzeń podmiotu, złożeń i deklaracji.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Kwoty idą do bazy w groszach.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_wysylki import Wysylka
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

# Dzień złożenia deklaracji: wcześniejsze z czynnego, nieodrzuconego złożenia i przyjętej wysyłki na produkcji.
# Z wysyłki to chwila wysłania, a wynik przychodzi później i nie jest chwilą złożenia. Test nie składa deklaracji.
# Oba zapisy mają chwilę w tym samym formacie UTC, więc MIN wybiera wcześniejszą chwilę.
_ZLOZONO_DEKLARACJI = """
SELECT MIN(x.chwila) FROM (
    SELECT z.zlozono AS chwila FROM zlozenie AS z
    WHERE z.deklaracja_id = d.id AND z.status <> 'odrzucone'
      AND z.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zlozenie AS c WHERE c.cofa_id = z.id)
    UNION ALL
    SELECT COALESCE(w.wyslano, w.zakonczono) AS chwila FROM wysylka AS w
    WHERE w.deklaracja_id = d.id AND w.wynik = 'przyjete'
      AND w.srodowisko = 'prod' AND w.kanal IN ('JPK', 'EDEKLARACJE', 'ZUS')
) AS x
"""
# Wspólny SELECT deklaracji: odczyt po numerze i lista wydanych dopisują tylko warunek.
_SELEKT_DEKLARACJI = (
    'SELECT d.id, d.rodzaj, d.od, d."do", d.osoba_id, d.numer_korekty, d.koryguje_id, d.powod_korekty, '
    f"d.schemat, d.obliczenie_id, d.plik_id, d.zatwierdzono, ({_ZLOZONO_DEKLARACJI}) FROM deklaracja AS d"
)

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
type _WierszWysylki = tuple[
    int, str, str, str, int | None, int | None, str, str | None, str | None, str | None, str | None, str | None
]
_KOLUMNY_WYSYLKI = (
    "w.id, w.kanal, w.srodowisko, w.rodzaj, w.deklaracja_id, w.plik_id, w.rozpoczeto, w.wyslano, "
    "w.numer_referencyjny, w.zakonczono, w.wynik, w.komunikat"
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
    sql = f"{_SELEKT_DEKLARACJI} WHERE d.rodzaj = ? AND d.zatwierdzono IS NOT NULL AND d.osoba_id IS ?"
    parametry: list[str | int | None] = [rodzaj, osoba_id]
    if okres is not None:
        sql += ' AND d.od = ? AND d."do" = ?'
        parametry.extend([okres.od.isoformat(), okres.do.isoformat()])
    sql += " ORDER BY d.numer_korekty, d.id"
    wiersze: list[_WierszDeklaracji] = conn.execute(sql, tuple(parametry)).fetchall()
    return tuple(_deklaracja(wiersz) for wiersz in wiersze)


def wstaw_wysylke(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    id_polecenia: str,
    kanal: str,
    srodowisko: str,
    rodzaj: str,
    odbiorcy: str | None,
    deklaracja_id: int | None,
    plik_id: int,
    w_tym_do_zaplaty_gr: int | None,
) -> int:
    return dodaj_zapis(
        conn,
        "wysylka",
        {
            "id_polecenia": id_polecenia,
            "kanal": kanal,
            "srodowisko": srodowisko,
            "rodzaj": rodzaj,
            "odbiorcy": odbiorcy,
            "deklaracja_id": deklaracja_id,
            "plik_id": plik_id,
            "w_tym_do_zaplaty_gr": w_tym_do_zaplaty_gr,
            "rozpoczeto": chwila_utc(teraz),
        },
        teraz=teraz,
    )


def wysylka_po_id(conn: sqlite3.Connection, wysylka_id: int) -> Wysylka | None:
    wiersz: _WierszWysylki | None = conn.execute(
        f"SELECT {_KOLUMNY_WYSYLKI} FROM wysylka AS w WHERE w.id = ?", (wysylka_id,)
    ).fetchone()
    return None if wiersz is None else _wysylka(wiersz)


def wysylka_po_polecenia(conn: sqlite3.Connection, id_polecenia: str) -> Wysylka | None:
    wiersz: _WierszWysylki | None = conn.execute(
        f"SELECT {_KOLUMNY_WYSYLKI} FROM wysylka AS w WHERE w.id_polecenia = ?", (id_polecenia,)
    ).fetchone()
    return None if wiersz is None else _wysylka(wiersz)


def wysylki(conn: sqlite3.Connection, tylko_otwarte: bool) -> tuple[Wysylka, ...]:
    """Próby od najstarszej. Bez wyniku to te bez `zakonczono`, bo baza trzyma oba pola razem."""
    filtr = " WHERE w.zakonczono IS NULL" if tylko_otwarte else ""
    wiersze: list[_WierszWysylki] = conn.execute(
        f"SELECT {_KOLUMNY_WYSYLKI} FROM wysylka AS w{filtr} ORDER BY w.rozpoczeto, w.id"
    ).fetchall()
    return tuple(_wysylka(wiersz) for wiersz in wiersze)


def otwarta_wysylka_deklaracji(conn: sqlite3.Connection, deklaracja_id: int) -> int | None:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM wysylka WHERE deklaracja_id = ? AND zakonczono IS NULL", (deklaracja_id,)
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def ostatni_odbiorcy(conn: sqlite3.Connection, rodzaj: str) -> str | None:
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT w.odbiorcy FROM wysylka AS w WHERE w.rodzaj = ? AND w.wynik = 'przyjete' "
        "ORDER BY w.rozpoczeto DESC, w.id DESC LIMIT 1",
        (rodzaj,),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def deklaracja(conn: sqlite3.Connection, deklaracja_id: int) -> Deklaracja | None:
    wiersz: _WierszDeklaracji | None = conn.execute(
        f"{_SELEKT_DEKLARACJI} WHERE d.id = ?", (deklaracja_id,)
    ).fetchone()
    return None if wiersz is None else _deklaracja(wiersz)


def plik_po_id(conn: sqlite3.Connection, plik_id: int) -> tuple[str, str] | None:
    wiersz: tuple[str, str] | None = conn.execute(
        "SELECT klucz, sha256 FROM plik WHERE id = ?", (plik_id,)
    ).fetchone()
    return wiersz


def wstaw_uzasadnienie(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    rodzaj: str,
    okres: str,
    deklaracja_id: int,
    nadplata_gr: int | None,
    uzasadnienie: str,
) -> int:
    return dodaj_zapis(
        conn,
        "deklaracja_uzasadnienie",
        {
            "rodzaj": rodzaj,
            "okres": okres,
            "deklaracja_id": deklaracja_id,
            "nadplata_gr": nadplata_gr,
            "uzasadnienie": uzasadnienie,
        },
        teraz=teraz,
    )


def _wysylka(wiersz: _WierszWysylki) -> Wysylka:
    (
        id_,
        kanal,
        srodowisko,
        rodzaj,
        deklaracja_id,
        plik_id,
        rozpoczeto,
        wyslano,
        numer_referencyjny,
        zakonczono,
        wynik,
        komunikat,
    ) = wiersz
    return Wysylka(
        id=id_,
        kanal=kanal,
        srodowisko=srodowisko,
        rodzaj=rodzaj,
        deklaracja_id=deklaracja_id,
        plik_id=plik_id,
        rozpoczeto=datetime.fromisoformat(rozpoczeto),
        wyslano=None if wyslano is None else datetime.fromisoformat(wyslano),
        numer_referencyjny=numer_referencyjny,
        zakonczono=None if zakonczono is None else datetime.fromisoformat(zakonczono),
        wynik=wynik,
        komunikat=komunikat,
    )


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
        zlozono=datetime.fromisoformat(zlozono).astimezone(WARSZAWA),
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
