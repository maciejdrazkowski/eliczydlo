"""SQL tabel `cit_koszt_powiazany` i `cit_udzialy_zbycie`: odczyt i zapisy przez `silnik.baza.zapis`.

Nic tu nie liczy i nie sprawdza reguł. Ułamki są tekstem, kwoty w groszach.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit.dane_podatki_szczegolne import (
    KosztPowiazany,
    OdbiorcaKosztow,
    RodzajZbywcy,
    ZbycieUdzialow,
    ZbycieZapisane,
)
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

_TABELA_KOSZT = "cit_koszt_powiazany"
_TABELA_ZBYCIE = "cit_udzialy_zbycie"

# Wiersz czynny nie ma cofnięcia, a cofnięcie jest osobnym wierszem z `cofa_id`. Tak samo w każdym zapytaniu o czynne.
sql_czynne_koszt = "c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_koszt_powiazany d WHERE d.cofa_id = c.id)"
sql_czynne_zbycie = "c.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_udzialy_zbycie d WHERE d.cofa_id = c.id)"

_KOLUMNY_KOSZT = (
    "c.id, c.rok_od, c.rok_do, c.nazwa, c.koszty_gr, c.stawka_zagraniczna, c.zwolniony, "
    "c.udzial_przychodow_od_podatnika, c.udzial_przekazany, c.dzialalnosc_w_ue, c.raj_lub_bez_wymiany, "
    "c.podatek_u_zrodla_gr"
)
_KOLUMNY_ZBYCIE = (
    "c.id, c.zbywca, c.rodzaj_zbywcy, c.zbywca_zagraniczny, c.dzien, c.udzial, c.dochod_gr, c.wartosc_rynkowa_gr"
)


def dodaj_koszt(conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime) -> int:
    return zapis.dodaj_zapis(conn, _TABELA_KOSZT, naglowek, teraz=teraz)


def cofnij_koszt(conn: sqlite3.Connection, koszt_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _TABELA_KOSZT, koszt_id, powod=powod, teraz=teraz)


def dodaj_zbycie(conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime) -> int:
    return zapis.dodaj_zapis(conn, _TABELA_ZBYCIE, naglowek, teraz=teraz)


def cofnij_zbycie(conn: sqlite3.Connection, zbycie_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _TABELA_ZBYCIE, zbycie_id, powod=powod, teraz=teraz)


def koszt_czynny(conn: sqlite3.Connection, koszt_id: int) -> bool:
    return conn.execute(
        f"SELECT 1 FROM cit_koszt_powiazany AS c WHERE c.id = ? AND {sql_czynne_koszt}", (koszt_id,),
    ).fetchone() is not None


def zbycie_czynne(conn: sqlite3.Connection, zbycie_id: int) -> bool:
    return conn.execute(
        f"SELECT 1 FROM cit_udzialy_zbycie AS c WHERE c.id = ? AND {sql_czynne_zbycie}", (zbycie_id,),
    ).fetchone() is not None


def czynne_koszty(conn: sqlite3.Connection, rok: Okres) -> tuple[KosztPowiazany, ...]:
    """Czynne koszty, których okres nachodzi na rok podatkowy spółki."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_KOSZT} FROM cit_koszt_powiazany AS c WHERE {sql_czynne_koszt} "
        "AND c.rok_od <= ? AND c.rok_do >= ? ORDER BY c.id",
        (rok.do.isoformat(), rok.od.isoformat()),
    ).fetchall()
    return tuple(_koszt(wiersz) for wiersz in wiersze)


def czynne_zbycia(conn: sqlite3.Connection) -> tuple[ZbycieZapisane, ...]:
    """Czynne transakcje zbycia wszystkich zbywców, po zbywcy i dniu. Cofnięte nie wchodzą."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY_ZBYCIE} FROM cit_udzialy_zbycie AS c WHERE {sql_czynne_zbycie} "
        "ORDER BY c.zbywca, c.dzien, c.id",
    ).fetchall()
    return tuple(_zbycie(wiersz) for wiersz in wiersze)


def _tekst(wartosc: object) -> str:
    if not isinstance(wartosc, str):
        raise ValueError("Wiersz cit_koszt_powiazany albo cit_udzialy_zbycie ma kolumnę innego typu. To błąd programu.")
    return wartosc


def _liczba(wartosc: object) -> int:
    if not isinstance(wartosc, int):
        raise ValueError("Wiersz cit_koszt_powiazany albo cit_udzialy_zbycie ma kolumnę innego typu. To błąd programu.")
    return wartosc


def _ulamek(wartosc: object) -> Decimal:
    return Decimal(_tekst(wartosc))


def _koszt(w: tuple[object, ...]) -> KosztPowiazany:
    (id_, rok_od, rok_do, nazwa, koszty_gr, stawka, zwolniony, udzial, przekazany, ue, raj, podatek_gr) = w
    return KosztPowiazany(
        id=_liczba(id_),
        rok=Okres(date.fromisoformat(_tekst(rok_od)), date.fromisoformat(_tekst(rok_do))),
        odbiorca=OdbiorcaKosztow(
            nazwa=_tekst(nazwa),
            koszty=z_groszy(_liczba(koszty_gr)),
            stawka_zagraniczna=_ulamek(stawka),
            zwolniony=_liczba(zwolniony) == 1,
            udzial_przychodow_od_podatnika=None if udzial is None else _ulamek(udzial),
            udzial_przekazany=_ulamek(przekazany),
            dzialalnosc_w_ue=_liczba(ue) == 1,
            raj_lub_bez_wymiany=_liczba(raj) == 1,
        ),
        podatek_u_zrodla=z_groszy(_liczba(podatek_gr)),
    )


def _zbycie(w: tuple[object, ...]) -> ZbycieZapisane:
    (id_, zbywca, rodzaj, zagraniczny, dzien, udzial, dochod_gr, wartosc_gr) = w
    return ZbycieZapisane(
        id=_liczba(id_),
        zbywca=_tekst(zbywca),
        rodzaj_zbywcy=RodzajZbywcy(_tekst(rodzaj)),
        zbywca_zagraniczny=_liczba(zagraniczny) == 1,
        transakcja=ZbycieUdzialow(
            dzien=date.fromisoformat(_tekst(dzien)),
            udzial=_ulamek(udzial),
            dochod=None if dochod_gr is None else z_groszy(_liczba(dochod_gr)),
            wartosc_rynkowa=None if wartosc_gr is None else z_groszy(_liczba(wartosc_gr)),
        ),
    )
