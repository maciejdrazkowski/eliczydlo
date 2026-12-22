"""Znacznik pracownika w szczególnych warunkach albo o szczególnym charakterze (FEP) w kartotece osoby.

Jeden wpis na osobę: od którego dnia składka na Fundusz Emerytur Pomostowych (art. 36 ust. 1 ustawy
o emeryturach pomostowych) się liczy, do którego dnia (puste, gdy trwa dalej) oraz podstawa wpisu, czyli
tekst z uzasadnieniem. Obowiązek ustaje z dniem zaprzestania pracy (art. 35 ust. 2). Program nie
sprawdza, czy praca jest szczególna; wpisuje to człowiek. Brak wpisu znaczy brak FEP, nie domyślną stawkę.
Odczyt i zapis bez reguł: odmowy i sprawdzenia są w `uslugi.place`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ZnacznikFep:
    ubezpieczony_id: int
    od_dnia: date
    podstawa: str
    do_dnia: date | None = None


def ustaw(conn: sqlite3.Connection, *, ubezpieczony_id: int, od_dnia: date, podstawa: str) -> None:
    """Zapisuje znacznik albo zastępuje poprzedni wpis tej osoby (nowy początek, bez daty końca)."""
    conn.execute(
        "INSERT INTO ubezpieczony_fep (ubezpieczony_id, od_dnia, podstawa) VALUES (?, ?, ?) "
        "ON CONFLICT (ubezpieczony_id) DO UPDATE SET od_dnia = excluded.od_dnia, "
        "podstawa = excluded.podstawa, do_dnia = NULL",
        (ubezpieczony_id, od_dnia.isoformat(), podstawa),
    )


def zakoncz(conn: sqlite3.Connection, *, ubezpieczony_id: int, do_dnia: date) -> None:
    """Wpisuje ostatni dzień obowiązku. Sprawdzenie, czy znacznik istnieje i czy `do_dnia` nie wypada
    przed `od_dnia`, robi `uslugi.place`."""
    conn.execute(
        "UPDATE ubezpieczony_fep SET do_dnia = ? WHERE ubezpieczony_id = ?",
        (do_dnia.isoformat(), ubezpieczony_id),
    )


def odczytaj(conn: sqlite3.Connection, ubezpieczony_id: int) -> ZnacznikFep | None:
    wiersz = conn.execute(
        "SELECT ubezpieczony_id, od_dnia, podstawa, do_dnia FROM ubezpieczony_fep WHERE ubezpieczony_id = ?",
        (ubezpieczony_id,),
    ).fetchone()
    if wiersz is None:
        return None
    return ZnacznikFep(
        ubezpieczony_id=wiersz[0],
        od_dnia=date.fromisoformat(wiersz[1]),
        podstawa=wiersz[2],
        do_dnia=None if wiersz[3] is None else date.fromisoformat(wiersz[3]),
    )


def obejmuje_dni(znacznik: ZnacznikFep, pierwszy: date, ostatni: date) -> bool:
    """Czy obowiązek przypada na choć jeden dzień z zakresu `pierwszy`..`ostatni`."""
    return znacznik.od_dnia <= ostatni and (znacznik.do_dnia is None or znacznik.do_dnia >= pierwszy)


def obejmuje_wszystkie_dni(znacznik: ZnacznikFep, pierwszy: date, ostatni: date) -> bool:
    """Czy obowiązek przypada na każdy dzień zakresu `pierwszy`..`ostatni`."""
    return znacznik.od_dnia <= pierwszy and (znacznik.do_dnia is None or znacznik.do_dnia >= ostatni)
