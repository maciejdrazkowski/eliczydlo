"""SQL listy płac: wiersze tabel listy, odczyt do wydruku. Reguł tu nie ma, sprawdza je usługa.

Kolumny podaje kod, nie użytkownik, więc nazwy wstawiane do zapytań są stałe. Wartości idą jako parametry.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import datetime

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.odczyt import sql_do_wydruku
from eliczydlo.silnik.okres import Okres

LISTA = "lista_plac"
POZYCJA = "lista_plac_pozycja"
SKLADNIK = "lista_plac_skladnik"
EKWIWALENT = "lista_plac_ekwiwalent"
EWIDENCJA = "lista_plac_ewidencja"
NIEOBECNOSC = "lista_plac_nieobecnosc"

# Pozycja z czynnej listy do wydruku: id listy, miesiąc, wypłata, przekazanie PPK, potem pola pozycji.
type SurowaPozycja = tuple[
    int, str, str, str | None,
    int, int, int, str | None, str | None, str | None, str | None,
    int | None, int | None, str | None, str | None, str | None, int | None, int | None,
]
type SurowySkladnik = tuple[int, str, int]


def wiersz(conn: sqlite3.Connection, tabela: str, wiersz_id: int) -> dict[str, SqlWartosc] | None:
    kursor = conn.execute(f"SELECT * FROM {tabela} WHERE id = ?", (wiersz_id,))
    wartosci = kursor.fetchone()
    if wartosci is None:
        return None
    return _slownik(kursor, wartosci)


def wiersz_listy_umowy(
    conn: sqlite3.Connection, tabela: str, lista_id: int, umowa_id: int
) -> dict[str, SqlWartosc] | None:
    kursor = conn.execute(
        f"SELECT * FROM {tabela} WHERE lista_plac_id = ? AND umowa_placowa_id = ?",
        (lista_id, umowa_id),
    )
    wartosci = kursor.fetchone()
    if wartosci is None:
        return None
    return _slownik(kursor, wartosci)


def wiersze(conn: sqlite3.Connection, tabela: str, kolumna: str, wartosc: int) -> list[dict[str, SqlWartosc]]:
    kursor = conn.execute(f"SELECT * FROM {tabela} WHERE {kolumna} = ? ORDER BY id", (wartosc,))
    return [_slownik(kursor, wiersz_) for wiersz_ in kursor.fetchall()]


def wstaw(
    conn: sqlite3.Connection, tabela: str, wartosci: Mapping[str, SqlWartosc], teraz: datetime
) -> int:
    dane: dict[str, SqlWartosc] = {**wartosci, "utworzono": chwila_utc(teraz)}
    kolumny = ", ".join(dane)
    znaki = ", ".join("?" for _ in dane)
    kursor = conn.execute(f"INSERT INTO {tabela} ({kolumny}) VALUES ({znaki})", tuple(dane.values()))
    if kursor.lastrowid is None:
        raise RuntimeError(f"Wstawienie do {tabela} nie zwróciło numeru wiersza.")
    return kursor.lastrowid


def zmien(conn: sqlite3.Connection, tabela: str, wiersz_id: int, wartosci: Mapping[str, SqlWartosc]) -> None:
    ustawienia = ", ".join(f"{kolumna} = ?" for kolumna in wartosci)
    conn.execute(f"UPDATE {tabela} SET {ustawienia} WHERE id = ?", (*wartosci.values(), wiersz_id))


def usun(conn: sqlite3.Connection, tabela: str, wiersz_id: int) -> None:
    conn.execute(f"DELETE FROM {tabela} WHERE id = ?", (wiersz_id,))


def pozycje_do_wydruku(conn: sqlite3.Connection, wyplaty: Okres) -> list[SurowaPozycja]:
    """Pozycje czynnych list z wypłatą w okresie. Lista zastąpiona korektą nie wchodzi, bo wchodzi korekta."""
    wiersze_: list[SurowaPozycja] = conn.execute(
        "SELECT l.id, l.miesiac_naleznosci, l.data_wyplaty, l.data_przekazania_ppk, "
        "p.id, p.osoba_id, p.umowa_placowa_id, p.rodzaj_umowy, p.kod_tytulu, p.kod_prawa, p.kod_niepelnosprawnosci, "
        "p.wymiar_licznik, p.wymiar_mianownik, p.kraj_rezydencji, p.rodzaj_podatku, p.punkt_zwolnienia, "
        "p.przekroczono_limit, p.zwolniona_fp "
        f"FROM {sql_do_wydruku(LISTA)} AS l "
        f"JOIN {POZYCJA} AS p ON p.lista_plac_id = l.id "
        "WHERE l.data_wyplaty BETWEEN ? AND ? ORDER BY l.data_wyplaty, l.id, p.id",
        (wyplaty.od.isoformat(), wyplaty.do.isoformat()),
    ).fetchall()
    return wiersze_


def skladniki_do_wydruku(conn: sqlite3.Connection, wyplaty: Okres) -> list[SurowySkladnik]:
    """Składniki pozycji czynnych list z wypłatą w okresie, w tym samym zakresie co `pozycje_do_wydruku`."""
    wiersze_: list[SurowySkladnik] = conn.execute(
        f"SELECT s.pozycja_id, s.skladnik, s.kwota_gr FROM {SKLADNIK} AS s "
        f"JOIN {POZYCJA} AS p ON p.id = s.pozycja_id "
        f"JOIN {sql_do_wydruku(LISTA)} AS l ON l.id = p.lista_plac_id "
        "WHERE l.data_wyplaty BETWEEN ? AND ?",
        (wyplaty.od.isoformat(), wyplaty.do.isoformat()),
    ).fetchall()
    return wiersze_


def _slownik(kursor: sqlite3.Cursor, wartosci: tuple[SqlWartosc, ...]) -> dict[str, SqlWartosc]:
    nazwy = [str(opis[0]) for opis in kursor.description]
    return dict(zip(nazwy, wartosci, strict=True))
