"""Znacznik pracownika w szczególnych warunkach albo o szczególnym charakterze (FEP) w kartotece osoby.

Jeden wpis na osobę: od którego dnia składka na Fundusz Emerytur Pomostowych (art. 36 ust. 1 ustawy
o emeryturach pomostowych) się liczy, i podstawa wpisu, czyli tekst z uzasadnieniem. Program nie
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


def ustaw(conn: sqlite3.Connection, *, ubezpieczony_id: int, od_dnia: date, podstawa: str) -> None:
    """Zapisuje znacznik albo zastępuje poprzedni wpis tej osoby (np. nowa data od której liczy się FEP)."""
    conn.execute(
        "INSERT INTO ubezpieczony_fep (ubezpieczony_id, od_dnia, podstawa) VALUES (?, ?, ?) "
        "ON CONFLICT (ubezpieczony_id) DO UPDATE SET od_dnia = excluded.od_dnia, podstawa = excluded.podstawa",
        (ubezpieczony_id, od_dnia.isoformat(), podstawa),
    )


def odczytaj(conn: sqlite3.Connection, ubezpieczony_id: int) -> ZnacznikFep | None:
    wiersz = conn.execute(
        "SELECT ubezpieczony_id, od_dnia, podstawa FROM ubezpieczony_fep WHERE ubezpieczony_id = ?",
        (ubezpieczony_id,),
    ).fetchone()
    if wiersz is None:
        return None
    return ZnacznikFep(
        ubezpieczony_id=wiersz[0],
        od_dnia=date.fromisoformat(wiersz[1]),
        podstawa=wiersz[2],
    )


def aktywny_w_miesiacu(znacznik: ZnacznikFep | None, ostatni_dzien_miesiaca: date) -> bool:
    """Składka liczy się za cały miesiąc, w którym znacznik się zaczyna (art. 37 ust. 1), więc wystarczy,
    że dzień początku przypada do końca miesiąca należności."""
    return znacznik is not None and znacznik.od_dnia <= ostatni_dzien_miesiaca
