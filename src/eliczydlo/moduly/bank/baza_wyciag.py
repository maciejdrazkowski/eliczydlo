"""Zapytania i zapisy wyciągów, pozycji i decyzji o rozjazdach. Funkcje nie sprawdzają reguł, to robi usługa."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.silnik.baza.odczyt import sql_czynne


class WyciagWiersz(NamedTuple):
    id: int
    rachunek: str
    data_otwarcia: date | None
    saldo_otwarcia: Decimal | None
    data_zamkniecia: date | None
    saldo_zamkniecia: Decimal | None


class DecyzjaWiersz(NamedTuple):
    id: int
    wyciag_id: int
    poprzedni_wyciag_id: int | None
    roznica_wal: Decimal | None
    powod: str
    cofa_id: int | None


class SaldoWyciagu(NamedTuple):
    dzien: date
    wyciag_id: int
    saldo: Decimal


class RuchRachunku(NamedTuple):
    dzien: date
    wyciag_id: int | None
    kolejnosc: int
    kwota: Decimal
    saldo: Decimal | None


class RachunekFirmy(NamedTuple):
    id: int
    nazwa: str
    numer_norm: str
    waluta: str | None


type _RzadWyciagu = tuple[int, str, str | None, str | None, str | None, str | None]
type _RzadDecyzji = tuple[int, int, int | None, str | None, str, int | None]


def wyciag_po_skrocie(conn: sqlite3.Connection, skrot: str) -> int | None:
    wiersz: tuple[int] | None = conn.execute("SELECT id FROM wyciag WHERE skrot = ?", (skrot,)).fetchone()
    return None if wiersz is None else wiersz[0]


def wyciag_po_id(conn: sqlite3.Connection, wyciag_id: int) -> WyciagWiersz | None:
    wiersz: _RzadWyciagu | None = conn.execute(
        "SELECT id, rachunek, data_otwarcia, saldo_otwarcia_wal, data_zamkniecia, saldo_zamkniecia_wal "
        "FROM wyciag WHERE id = ?",
        (wyciag_id,),
    ).fetchone()
    return None if wiersz is None else _wyciag(wiersz)


def pozycja_po_skrocie_istnieje(conn: sqlite3.Connection, skrot: str) -> bool:
    return conn.execute("SELECT 1 FROM wyciag_pozycja WHERE skrot = ? LIMIT 1", (skrot,)).fetchone() is not None


def wstaw_wyciag(
    conn: sqlite3.Connection,
    *,
    rachunek: str,
    format: str,
    numer: str | None,
    waluta: str | None,
    saldo_otwarcia: str | None,
    saldo_zamkniecia: str | None,
    data_otwarcia: str | None,
    data_zamkniecia: str | None,
    suma: str,
    nazwa_pliku: str,
    plik_id: int,
    skrot: str,
    utworzono: str,
) -> int:
    kursor = conn.execute(
        "INSERT INTO wyciag (rachunek, format, numer, waluta, saldo_otwarcia_wal, saldo_zamkniecia_wal, "
        "data_otwarcia, data_zamkniecia, suma_pliku_wal, nazwa_pliku, plik_id, skrot, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rachunek,
            format,
            numer,
            waluta,
            saldo_otwarcia,
            saldo_zamkniecia,
            data_otwarcia,
            data_zamkniecia,
            suma,
            nazwa_pliku,
            plik_id,
            skrot,
            utworzono,
        ),
    )
    return int(kursor.lastrowid or 0)


def wstaw_pozycje(
    conn: sqlite3.Connection,
    *,
    wyciag_id: int,
    kolejnosc: int,
    rachunek: str,
    waluta: str | None,
    data_waluty: str,
    data_ksiegowania: str | None,
    kwota: str,
    saldo_po: str | None,
    opis: str,
    kontrahent_nazwa: str | None,
    kontrahent_rachunek: str | None,
    referencja: str | None,
    skrot: str,
    utworzono: str,
) -> int:
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (wyciag_id, kolejnosc, rachunek, waluta, data_waluty, data_ksiegowania, "
        "kwota_wal, saldo_po_wal, opis, kontrahent_nazwa, kontrahent_rachunek, referencja, skrot, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            wyciag_id,
            kolejnosc,
            rachunek,
            waluta,
            data_waluty,
            data_ksiegowania,
            kwota,
            saldo_po,
            opis,
            kontrahent_nazwa,
            kontrahent_rachunek,
            referencja,
            skrot,
            utworzono,
        ),
    )
    return int(kursor.lastrowid or 0)


def podobne_pozycje(
    conn: sqlite3.Connection, rachunek: str, data_waluty: str, kwota: str, skrot: str, plik_id: int
) -> int:
    # Ta sama operacja z innego pliku ma inny skrót, bo CSV i MT940 różnią się polami. Dlatego liczy się dzień i kwota.
    wiersz: tuple[int] = conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja AS p JOIN wyciag AS w ON w.id = p.wyciag_id "
        "WHERE p.rachunek = ? AND p.data_waluty = ? AND p.kwota_wal = ? AND p.skrot <> ? AND w.plik_id IS NOT ?",
        (rachunek, data_waluty, kwota, skrot, plik_id),
    ).fetchone()
    return wiersz[0]


def suma_pozycji(conn: sqlite3.Connection, wyciag_id: int) -> Decimal:
    wartosci: list[tuple[str]] = conn.execute(
        "SELECT kwota_wal FROM wyciag_pozycja WHERE wyciag_id = ?", (wyciag_id,)
    ).fetchall()
    return sum((Decimal(wartosc) for (wartosc,) in wartosci), Decimal("0"))


def aktywne_decyzje(conn: sqlite3.Connection) -> list[DecyzjaWiersz]:
    # Decyzja działa, dopóki nie ma wiersza, który ją cofa. Wiersz cofnięcia sam nie jest decyzją.
    wiersze: list[_RzadDecyzji] = conn.execute(
        "SELECT d.id, d.wyciag_id, d.poprzedni_wyciag_id, d.roznica_wal, d.powod, d.cofa_id "
        "FROM wyciag_rozjazd_decyzja AS d "
        "WHERE d.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM wyciag_rozjazd_decyzja AS c WHERE c.cofa_id = d.id) "
        "ORDER BY d.id"
    ).fetchall()
    return [_decyzja(wiersz) for wiersz in wiersze]


def aktywna_decyzja(conn: sqlite3.Connection, wyciag_id: int, poprzedni_id: int | None) -> DecyzjaWiersz | None:
    for decyzja in aktywne_decyzje(conn):
        if decyzja.wyciag_id == wyciag_id and decyzja.poprzedni_wyciag_id == poprzedni_id:
            return decyzja
    return None


def decyzja_po_id(conn: sqlite3.Connection, decyzja_id: int) -> DecyzjaWiersz | None:
    wiersz: _RzadDecyzji | None = conn.execute(
        "SELECT id, wyciag_id, poprzedni_wyciag_id, roznica_wal, powod, cofa_id "
        "FROM wyciag_rozjazd_decyzja WHERE id = ?",
        (decyzja_id,),
    ).fetchone()
    return None if wiersz is None else _decyzja(wiersz)


def czy_cofnieta(conn: sqlite3.Connection, decyzja_id: int) -> bool:
    return (
        conn.execute("SELECT 1 FROM wyciag_rozjazd_decyzja WHERE cofa_id = ? LIMIT 1", (decyzja_id,)).fetchone()
        is not None
    )


def wstaw_decyzje(
    conn: sqlite3.Connection,
    *,
    wyciag_id: int,
    poprzedni_id: int | None,
    roznica: str | None,
    powod: str,
    cofa_id: int | None,
    powod_cofniecia: str | None,
    utworzono: str,
) -> int:
    kursor = conn.execute(
        "INSERT INTO wyciag_rozjazd_decyzja (wyciag_id, poprzedni_wyciag_id, roznica_wal, powod, cofa_id, "
        "powod_cofniecia, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (wyciag_id, poprzedni_id, roznica, powod, cofa_id, powod_cofniecia, utworzono),
    )
    return int(kursor.lastrowid or 0)


def rachunki_z_wyciagami(conn: sqlite3.Connection) -> list[str]:
    return [rachunek for (rachunek,) in conn.execute("SELECT DISTINCT rachunek FROM wyciag ORDER BY rachunek")]


def wyciagi_z_saldami(conn: sqlite3.Connection, rachunek: str) -> list[WyciagWiersz]:
    # Ciągłość liczy tylko wyciągi z oboma saldami, w kolejności zamknięcia i wpisu.
    wiersze: list[_RzadWyciagu] = conn.execute(
        "SELECT id, rachunek, data_otwarcia, saldo_otwarcia_wal, data_zamkniecia, saldo_zamkniecia_wal "
        "FROM wyciag WHERE rachunek = ? AND saldo_otwarcia_wal IS NOT NULL AND saldo_zamkniecia_wal IS NOT NULL "
        "ORDER BY data_zamkniecia, id",
        (rachunek,),
    ).fetchall()
    return [_wyciag(wiersz) for wiersz in wiersze]


def poprzedni_z_saldami(
    conn: sqlite3.Connection, rachunek: str, data_zamkniecia: date, wyciag_id: int
) -> WyciagWiersz | None:
    wiersz: _RzadWyciagu | None = conn.execute(
        "SELECT id, rachunek, data_otwarcia, saldo_otwarcia_wal, data_zamkniecia, saldo_zamkniecia_wal FROM wyciag "
        "WHERE rachunek = ? AND saldo_otwarcia_wal IS NOT NULL AND saldo_zamkniecia_wal IS NOT NULL "
        "AND (data_zamkniecia, id) < (?, ?) ORDER BY data_zamkniecia DESC, id DESC LIMIT 1",
        (rachunek, data_zamkniecia.isoformat(), wyciag_id),
    ).fetchone()
    return None if wiersz is None else _wyciag(wiersz)


def saldy_wyciagow_do(conn: sqlite3.Connection, rachunek: str, dzien: date) -> list[SaldoWyciagu]:
    wiersze = conn.execute(
        "SELECT data_zamkniecia, id, saldo_zamkniecia_wal FROM wyciag "
        "WHERE rachunek = ? AND saldo_zamkniecia_wal IS NOT NULL AND data_zamkniecia <= ?",
        (rachunek, dzien.isoformat()),
    ).fetchall()
    return [SaldoWyciagu(date.fromisoformat(d), wid, Decimal(s)) for d, wid, s in wiersze]


def ruchy_rachunku_do(conn: sqlite3.Connection, rachunek: str, dzien: date) -> list[RuchRachunku]:
    # Dzień ruchu to dzień księgowania, a bez niego dzień waluty.
    wiersze = conn.execute(
        "SELECT COALESCE(data_ksiegowania, data_waluty), wyciag_id, kolejnosc, kwota_wal, saldo_po_wal "
        "FROM wyciag_pozycja WHERE rachunek = ? AND COALESCE(data_ksiegowania, data_waluty) <= ?",
        (rachunek, dzien.isoformat()),
    ).fetchall()
    return [
        RuchRachunku(
            date.fromisoformat(d),
            wid,
            kolejnosc or 0,
            Decimal(kwota),
            None if saldo is None else Decimal(saldo),
        )
        for d, wid, kolejnosc, kwota, saldo in wiersze
    ]


def rachunki_czynne_firmy(conn: sqlite3.Connection) -> list[RachunekFirmy]:
    wiersze = conn.execute(
        "SELECT id, nazwa, numer_norm, waluta FROM rachunek_bankowy "
        "WHERE czyj = 'wlasny' AND wycofano IS NULL ORDER BY CASE WHEN domyslny = 1 THEN 0 ELSE 1 END, nazwa, id"
    ).fetchall()
    return [RachunekFirmy(id_, nazwa, numer, waluta) for id_, nazwa, numer, waluta in wiersze]


def kontrahent_rachunek_zaplaty(conn: sqlite3.Connection, zaplata_id: int) -> str | None:
    # Zapłata czytana przez `sql_czynne`, a wystornowana też ma czynny wiersz, więc jej numer zostaje.
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT p.kontrahent_rachunek FROM "
        f"{sql_czynne('zaplata')} AS z JOIN wyciag_pozycja AS p ON p.id = z.wyciag_pozycja_id "
        "WHERE z.id = ?",
        (zaplata_id,),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def _wyciag(wiersz: _RzadWyciagu) -> WyciagWiersz:
    id_, rachunek, data_otwarcia, saldo_otwarcia, data_zamkniecia, saldo_zamkniecia = wiersz
    return WyciagWiersz(
        id=id_,
        rachunek=rachunek,
        data_otwarcia=_data(data_otwarcia),
        saldo_otwarcia=_kwota(saldo_otwarcia),
        data_zamkniecia=_data(data_zamkniecia),
        saldo_zamkniecia=_kwota(saldo_zamkniecia),
    )


def _decyzja(wiersz: _RzadDecyzji) -> DecyzjaWiersz:
    id_, wyciag_id, poprzedni_id, roznica, powod, cofa_id = wiersz
    return DecyzjaWiersz(
        id=id_,
        wyciag_id=wyciag_id,
        poprzedni_wyciag_id=poprzedni_id,
        roznica_wal=_kwota(roznica),
        powod=powod,
        cofa_id=cofa_id,
    )


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _kwota(tekst: str | None) -> Decimal | None:
    return None if tekst is None else Decimal(tekst)
