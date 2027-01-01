"""Zapisy proporcji: rodzaj zapisu w tabeli obliczeń i odczyt ostatniego zapisu za rok."""

from __future__ import annotations

import sqlite3
from typing import assert_never

from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, RodzajProporcji
from eliczydlo.silnik.okres import Okres


def rodzaj_zapisu(rodzaj: RodzajProporcji, cel: CelProporcji) -> str:
    # Rodzaj zapisu rozdziela proporcje sprzedaży i działalności oraz proporcję wstępną od korekty za rok.
    match rodzaj:
        case RodzajProporcji.SPRZEDAZ:
            match cel:
                case CelProporcji.WSTEPNA: return "vat_proporcja_wstepna"
                case CelProporcji.ZAKONCZONY_ROK: return "vat_proporcja_roku"
                case _: assert_never(cel)
        case RodzajProporcji.DZIALALNOSC:
            match cel:
                case CelProporcji.WSTEPNA: return "vat_proporcja_wstepna_dzialalnosc"
                case CelProporcji.ZAKONCZONY_ROK: return "vat_proporcja_roku_dzialalnosc"
                case _: assert_never(cel)
        case _:
            assert_never(rodzaj)


def ostatni_zapis(conn: sqlite3.Connection, rodzaj: str, okres: Okres) -> int | None:
    # Zapis z przeniesienia nie ma śladu, więc nie jest zapisaną proporcją programu.
    wiersz: tuple[int] | None = conn.execute(
        'SELECT id FROM obliczenie_zapisane WHERE rodzaj = ? AND od = ? AND "do" = ? '
        "AND pochodzenie = 'silnik' ORDER BY id DESC LIMIT 1",
        (rodzaj, okres.od.isoformat(), okres.do.isoformat()),
    ).fetchone()
    return None if wiersz is None else wiersz[0]
