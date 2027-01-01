"""Zapis obliczeń: ślad w JSON i kwoty w groszach tylko z wyników w złotych.

Ślad trzyma kwoty bez zaokrąglenia. Grosze powstają dopiero przy kwotach z wyników,
bo tylko one trafiają do sum i do dokumentów dla urzędu.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import Jednostka, na_grosze, z_groszy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie, do_json, z_json


@dataclass(frozen=True, slots=True)
class KwotaZapisana:
    klucz: str
    nazwa: str
    kwota: Decimal


def zapisz_obliczenie(
    conn: sqlite3.Connection,
    o: Obliczenie,
    *,
    rodzaj: str,
    okres: Okres,
    teraz: datetime,
    osoba_id: int | None = None,
    wspolnik_id: int | None = None,
) -> int:
    utworzono = chwila_utc(teraz)
    # Grosze liczy się przed pierwszym zapisem, żeby błąd programu nie zostawił nagłówka bez kwot.
    wiersze: list[tuple[str, str, int]] = []
    for klucz in o.wyniki:
        kwota = o.kwota(klucz)
        if kwota.jednostka is Jednostka.ZL:
            wiersze.append((klucz, kwota.nazwa, na_grosze(kwota.wartosc)))
    # Ślad w wierszu idzie postacią z `silnik.slad`, bo tylko ona ma wersję i jedną listę węzłów.
    kursor = conn.execute(
        'INSERT INTO obliczenie_zapisane '
        '(rodzaj, od, "do", osoba_id, wspolnik_id, pochodzenie, slad_json, utworzono) '
        "VALUES (?, ?, ?, ?, ?, 'silnik', ?, ?)",
        (
            rodzaj,
            okres.od.isoformat(),
            okres.do.isoformat(),
            osoba_id,
            wspolnik_id,
            do_json(o),
            utworzono,
        ),
    )
    obliczenie_id = kursor.lastrowid
    if obliczenie_id is None:
        raise RuntimeError("SQLite nie zwrócił numeru zapisanego obliczenia.")
    conn.executemany(
        "INSERT INTO obliczenie_kwota (obliczenie_id, klucz, nazwa, kwota_gr, utworzono) "
        "VALUES (?, ?, ?, ?, ?)",
        [(obliczenie_id, klucz, nazwa, grosze, utworzono) for klucz, nazwa, grosze in wiersze],
    )
    return obliczenie_id


def wczytaj_obliczenie(conn: sqlite3.Connection, obliczenie_id: int) -> Obliczenie | None:
    pochodzenie, slad = _wiersz(conn, obliczenie_id)
    # Przeniesione obliczenie nie ma śladu, bo stary program go nie zapisywał.
    if pochodzenie == "przeniesione":
        return None
    if slad is None:
        raise ValueError(f"Obliczenie {obliczenie_id} ma pochodzenie silnik bez śladu.")
    return z_json(slad)


def kwoty_obliczenia(conn: sqlite3.Connection, obliczenie_id: int) -> tuple[KwotaZapisana, ...]:
    _wiersz(conn, obliczenie_id)
    wiersze: list[tuple[str, str, int]] = conn.execute(
        "SELECT klucz, nazwa, kwota_gr FROM obliczenie_kwota WHERE obliczenie_id = ? ORDER BY id",
        (obliczenie_id,),
    ).fetchall()
    return tuple(
        KwotaZapisana(klucz=klucz, nazwa=nazwa, kwota=z_groszy(grosze))
        for klucz, nazwa, grosze in wiersze
    )


def _wiersz(conn: sqlite3.Connection, obliczenie_id: int) -> tuple[str, str | None]:
    wiersz: tuple[str, str | None] | None = conn.execute(
        "SELECT pochodzenie, slad_json FROM obliczenie_zapisane WHERE id = ?",
        (obliczenie_id,),
    ).fetchone()
    if wiersz is None:
        raise KeyError(f"Brak obliczenia {obliczenie_id}.")
    return wiersz
