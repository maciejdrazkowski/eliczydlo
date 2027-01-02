"""SQL ewidencji prezentów osób (art. 7 ust. 4 pkt 1 ustawy o VAT): zapis, storno, poprawka i odczyty. Bez reguł i bez dziennika."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.vat.dane_przekazanie import Prezent, WyborStawki
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

_TABELA = "vat_prezent"
# Czynny zapis to pierwotny albo poprawka, którego nie odwrócił storno. Storno sam nie jest czynny.
_CZYNNE = (
    "p.rodzaj_zapisu IN ('pierwotny', 'poprawka') AND NOT EXISTS "
    "(SELECT 1 FROM vat_prezent s WHERE s.koryguje_id = p.id AND s.rodzaj_zapisu = 'storno')"
)
_KOLUMNY = "p.id, p.osoba, p.data, p.wartosc_gr, p.stawka, p.prawo_do_odliczenia, p.vat_wpis_id"


def _prezent(wiersz: tuple[int, str, str, int, str, int, int | None]) -> Prezent:
    id_, osoba, data, wartosc_gr, stawka, prawo, vat_wpis_id = wiersz
    return Prezent(
        id=id_,
        osoba=osoba,
        dzien=date.fromisoformat(data),
        wartosc=z_groszy(wartosc_gr),
        stawka=WyborStawki[stawka.upper()],
        prawo_do_odliczenia=bool(prawo),
        vat_wpis_id=vat_wpis_id,
    )


def dodaj(
    conn: sqlite3.Connection,
    osoba: str,
    dzien: date,
    opis: str,
    wartosc: Decimal,
    stawka: WyborStawki,
    prawo: bool,
    teraz: datetime,
) -> int:
    naglowek: dict[str, int | str] = {
        "osoba": osoba,
        "data": dzien.isoformat(),
        "opis": opis,
        "wartosc_gr": na_grosze(wartosc),
        "stawka": stawka.name.lower(),
        "rodzaj_zapisu": "pierwotny",
        "prawo_do_odliczenia": int(prawo),
    }
    return zapis.dodaj_zapis(conn, _TABELA, naglowek, teraz=teraz)


def poprawka(conn: sqlite3.Connection, prezent_id: int, powod: str, teraz: datetime) -> int:
    # Poprawka powstaje po stornie, z danymi cofniętego zapisu, bez wpisu VAT. Wpis VAT dopina się do niej dopiero przy ponownym opodatkowaniu.
    osoba, data, opis, wartosc_gr, stawka, prawo = conn.execute(
        "SELECT osoba, data, opis, wartosc_gr, stawka, prawo_do_odliczenia FROM vat_prezent WHERE id = ?",
        (prezent_id,),
    ).fetchone()
    naglowek: dict[str, int | str] = {
        "osoba": osoba,
        "data": data,
        "opis": opis,
        "wartosc_gr": wartosc_gr,
        "stawka": stawka,
        "prawo_do_odliczenia": prawo,
        "rodzaj_zapisu": "poprawka",
        "koryguje_id": prezent_id,
        "powod_korekty": powod,
    }
    return zapis.dodaj_zapis(conn, _TABELA, naglowek, teraz=teraz)


def storno(conn: sqlite3.Connection, prezent_id: int, powod: str, teraz: datetime) -> int:
    return zapis.stornuj(conn, _TABELA, prezent_id, naglowek={}, powod=powod, teraz=teraz)


def dopnij(conn: sqlite3.Connection, prezent_id: int, wpis_id: int) -> None:
    zapis.dopnij(conn, _TABELA, prezent_id, {"vat_wpis_id": wpis_id})


def prezent(conn: sqlite3.Connection, prezent_id: int) -> Prezent | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM vat_prezent p WHERE p.id = ? AND {_CZYNNE}",
        (prezent_id,),
    ).fetchone()
    return None if wiersz is None else _prezent(wiersz)


def prezent_z_wpisem(conn: sqlite3.Connection, wpis_id: int) -> int | None:
    wiersz: tuple[int] | None = conn.execute("SELECT id FROM vat_prezent WHERE vat_wpis_id = ?", (wpis_id,)).fetchone()
    return None if wiersz is None else int(wiersz[0])


def czynne(conn: sqlite3.Connection, osoba: str, rok: int) -> tuple[Prezent, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM vat_prezent p "
        f"WHERE p.osoba = ? AND substr(p.data, 1, 4) = ? AND {_CZYNNE} ORDER BY p.id",
        (osoba, f"{rok:04d}"),
    ).fetchall()
    return tuple(_prezent(wiersz) for wiersz in wiersze)


def czynne_roku(conn: sqlite3.Connection, rok: int) -> tuple[Prezent, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM vat_prezent p "
        f"WHERE substr(p.data, 1, 4) = ? AND {_CZYNNE} ORDER BY p.osoba, p.id",
        (f"{rok:04d}",),
    ).fetchall()
    return tuple(_prezent(wiersz) for wiersz in wiersze)


def suma_osoby(conn: sqlite3.Connection, osoba: str, rok: int) -> Decimal:
    # Storno ma kwotę z przeciwnym znakiem, więc suma wszystkich zapisów roku daje wartość czynnych prezentów.
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(wartosc_gr), 0) FROM vat_prezent WHERE osoba = ? AND substr(data, 1, 4) = ?",
        (osoba, f"{rok:04d}"),
    ).fetchone()
    return z_groszy(int(wiersz[0]))
