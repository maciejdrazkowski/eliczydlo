"""Zapytania odczytu rachunków kontrahenta i pozycji wyciągu. Funkcje nie liczą reguł, to robi usługa odczytu."""

from __future__ import annotations

import sqlite3

from eliczydlo.silnik.baza.odczyt import sql_czynne

# Kolejność kolumn: id, numer_norm, waluta, nazwa, zrodlo, zrodlo_dzien, wynik i dzień najnowszego sprawdzenia.
type WierszRachunku = tuple[int, str, str | None, str, str, str | None, int | None, str | None]
# Kolejność kolumn: id, referencja, kontrahent_nazwa, opis, data_waluty, kwota_wal i waluta pozycji albo rachunku.
type WierszPozycji = tuple[int, str | None, str | None, str, str, str, str | None]


def rachunki_kontrahenta(conn: sqlite3.Connection, nip: str) -> list[WierszRachunku]:
    # Sprawdzenie bierze się z najnowszego wiersza z wynikiem dla tej pary. Bez takiego wiersza kolumny są puste.
    return conn.execute(
        "SELECT r.id, r.numer_norm, r.waluta, r.nazwa, r.zrodlo, r.zrodlo_dzien, s.wynik, s.na_dzien "
        "FROM rachunek_bankowy AS r "
        "LEFT JOIN kontrahent_sprawdzenie AS s ON s.id = ("
        "SELECT MAX(x.id) FROM kontrahent_sprawdzenie AS x "
        "WHERE x.rodzaj = 'rachunek' AND x.nip = r.nip AND x.rachunek = r.numer_norm AND x.wynik IS NOT NULL) "
        "WHERE r.czyj = 'kontrahent' AND r.nip = ? AND r.wycofano IS NULL "
        "ORDER BY r.id",
        (nip,),
    ).fetchall()


def pozycje_wyciagu(conn: sqlite3.Connection, pozycja_id: int | None) -> list[WierszPozycji]:
    # Numery rachunków są unikalne w całej tabeli, więc złączenie po numerze trafia w jeden rachunek firmy albo kontrahenta.
    # Gdy plik nie podał waluty pozycji, bierze się walutę rachunku.
    warunek = "" if pozycja_id is None else " WHERE p.id = ?"
    parametry: tuple[int, ...] = () if pozycja_id is None else (pozycja_id,)
    return conn.execute(
        "SELECT p.id, p.referencja, p.kontrahent_nazwa, p.opis, p.data_waluty, p.kwota_wal, "
        "COALESCE(p.waluta, r.waluta) "
        "FROM wyciag_pozycja AS p LEFT JOIN rachunek_bankowy AS r ON r.numer_norm = p.rachunek" + warunek + " ORDER BY p.id",
        parametry,
    ).fetchall()


def zaksiegowane_pozycje(conn: sqlite3.Connection, pozycja_id: int | None) -> set[int]:
    # Zapłata czytana przez `sql_czynne` obejmuje też storno i wiersz, który storno zniosło. Liczy się tylko zapłata,
    # której żaden wiersz storna nie zniósł, tak jak warunek wyzwalacza `trg_zaplata_czynny`.
    zaplaty = (
        f"SELECT z.wyciag_pozycja_id FROM {sql_czynne('zaplata')} AS z "
        "WHERE z.wyciag_pozycja_id IS NOT NULL AND z.rodzaj_zapisu <> 'storno' AND (? IS NULL OR z.wyciag_pozycja_id = ?) "
        "AND NOT EXISTS (SELECT 1 FROM zaplata AS c WHERE c.koryguje_id = z.id AND c.rodzaj_zapisu = 'storno')"
    )
    # Decyzja działa, dopóki nie ma wiersza, który ją cofa. Wiersz cofnięcia sam nie jest decyzją.
    decyzje = (
        "SELECT d.pozycja_id FROM wyciag_pozycja_decyzja AS d "
        "WHERE d.decyzja = 'przyjeta' AND d.rodzaj IN ('wplata', 'prowizja', 'zaliczka') AND (? IS NULL OR d.pozycja_id = ?) "
        "AND d.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM wyciag_pozycja_decyzja AS c WHERE c.cofa_id = d.id)"
    )
    wynik: set[int] = set()
    for zapytanie in (zaplaty, decyzje):
        wynik.update(int(wiersz[0]) for wiersz in conn.execute(zapytanie, (pozycja_id, pozycja_id)).fetchall())
    return wynik
