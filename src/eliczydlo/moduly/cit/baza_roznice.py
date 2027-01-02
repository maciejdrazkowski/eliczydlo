"""SQL tabeli `roznica_podatkowa`: odczyt i zapisy przez `silnik.baza.zapis`. Nic tu nie liczy i nie sprawdza reguł."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit.dane_roznice import CharakterRoznicy, KategoriaNkup, RodzajRoznicy, ZrodloPrzychodow
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

_TABELA = "roznica_podatkowa"

# Wiersz czynny nie ma cofnięcia, a cofnięcie jest osobnym wierszem z `cofa_id`. Tak samo w każdym zapytaniu o czynne.
sql_czynne = "r.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM roznica_podatkowa c WHERE c.cofa_id = r.id)"

_KOLUMNY = (
    "r.id, r.rodzaj, r.zrodlo, r.kategoria, r.charakter, r.rok_ujecia_w_ksiegach, r.nieujete_w_ksiegach, "
    "r.data_ujecia, r.kwota_gr, r.opis, r.podstawa_prawna, r.dotyczy_id, r.odwraca_id, r.okres_dra, r.cofa_id, "
    "EXISTS (SELECT 1 FROM roznica_podatkowa c WHERE c.cofa_id = r.id) AS cofnieta, "
    "r.pozycja_placy_id, r.ppk"
)


@dataclass(frozen=True, slots=True)
class Zapis:
    id: int
    rodzaj: RodzajRoznicy
    zrodlo: ZrodloPrzychodow
    kategoria: KategoriaNkup | None
    charakter: CharakterRoznicy | None
    rok_ujecia_w_ksiegach: int | None
    # Baza trzyma 1 albo NULL, więc NULL to brak odpowiedzi, a nie „nie”.
    nieujete_w_ksiegach: bool
    data_ujecia: date
    kwota: Decimal
    opis: str
    podstawa_prawna: str
    dotyczy_id: int | None
    odwraca_id: int | None
    okres_dra: str | None
    cofa_id: int | None
    cofnieta: bool
    pozycja_placy_id: int | None
    ppk: bool


def wczytaj(conn: sqlite3.Connection, roznica_id: int) -> Zapis | None:
    wiersz = conn.execute(f"SELECT {_KOLUMNY} FROM roznica_podatkowa AS r WHERE r.id = ?", (roznica_id,)).fetchone()
    return None if wiersz is None else _zapis(wiersz)


def czynne_w_okresie(conn: sqlite3.Connection, okres: Okres) -> tuple[Zapis, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM roznica_podatkowa AS r WHERE {sql_czynne} "
        "AND r.data_ujecia BETWEEN ? AND ? ORDER BY r.data_ujecia, r.id",
        (okres.od.isoformat(), okres.do.isoformat()),
    ).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def czesci(conn: sqlite3.Connection, roznica_id: int) -> tuple[Zapis, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM roznica_podatkowa AS r WHERE {sql_czynne} AND r.dotyczy_id = ? ORDER BY r.id",
        (roznica_id,),
    ).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def czynne_plac(conn: sqlite3.Connection, okres_dra: str, pozycje: tuple[int, ...]) -> tuple[Zapis, ...]:
    """Czynne NKUP płac: składki miesiąca DRA oraz wynagrodzenia i PPK pozycji tego miesiąca."""
    # Bez pozycji nie dokleja się warunku, bo pusta lista `IN ()` zależy od wersji SQLite.
    warunek = (" OR r.pozycja_placy_id IN (" + ", ".join("?" for _ in pozycje) + ")") if pozycje else ""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM roznica_podatkowa AS r WHERE {sql_czynne} AND r.rodzaj = 'nkup' "
        f"AND (r.okres_dra = ?{warunek}) ORDER BY r.id",
        (okres_dra, *pozycje),
    ).fetchall()
    return tuple(_zapis(wiersz) for wiersz in wiersze)


def odwrocenie(conn: sqlite3.Connection, roznica_id: int) -> Zapis | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM roznica_podatkowa AS r WHERE {sql_czynne} AND r.odwraca_id = ? ORDER BY r.id",
        (roznica_id,),
    ).fetchone()
    return None if wiersz is None else _zapis(wiersz)


def dodaj(conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime) -> int:
    return zapis.dodaj_zapis(conn, _TABELA, naglowek, teraz=teraz)


def cofnij(conn: sqlite3.Connection, roznica_id: int, powod: str, teraz: datetime) -> int:
    return zapis.cofnij(conn, _TABELA, roznica_id, powod=powod, teraz=teraz)


def dopnij(conn: sqlite3.Connection, roznica_id: int, wartosci: dict[str, int | str | None]) -> None:
    zapis.dopnij(conn, _TABELA, roznica_id, wartosci)


def _zapis(w: tuple[object, ...]) -> Zapis:
    (
        id_, rodzaj, zrodlo, kategoria, charakter, rok, nieujete, data_ujecia, kwota_gr, opis,
        podstawa, dotyczy_id, odwraca_id, okres_dra, cofa_id, cofnieta, pozycja_placy_id, ppk,
    ) = w
    if not isinstance(id_, int) or not isinstance(kwota_gr, int) or not isinstance(data_ujecia, str):
        raise ValueError("Wiersz roznica_podatkowa ma kolumny innego typu. To błąd programu.")
    return Zapis(
        id=id_,
        rodzaj=RodzajRoznicy(rodzaj),
        zrodlo=ZrodloPrzychodow(zrodlo),
        kategoria=None if kategoria is None else KategoriaNkup(kategoria),
        charakter=None if charakter is None else CharakterRoznicy(charakter),
        rok_ujecia_w_ksiegach=rok if isinstance(rok, int) else None,
        nieujete_w_ksiegach=nieujete == 1,
        data_ujecia=date.fromisoformat(data_ujecia),
        kwota=z_groszy(kwota_gr),
        opis=str(opis),
        podstawa_prawna=str(podstawa),
        dotyczy_id=dotyczy_id if isinstance(dotyczy_id, int) else None,
        odwraca_id=odwraca_id if isinstance(odwraca_id, int) else None,
        okres_dra=okres_dra if isinstance(okres_dra, str) else None,
        cofa_id=cofa_id if isinstance(cofa_id, int) else None,
        cofnieta=bool(cofnieta),
        pozycja_placy_id=pozycja_placy_id if isinstance(pozycja_placy_id, int) else None,
        ppk=ppk == 1,
    )
