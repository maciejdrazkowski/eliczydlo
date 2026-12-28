"""Miesiąc i rok, za które program pokazuje dane.

Okno i strona biorą miesiąc stąd, a nie z własnego zegara. Miesiąc domyślny to ostatni
zakończony miesiąc kalendarzowy, nie wcześniejszy niż miesiąc startu działalności.
Rok rozliczany to ostatni rok (w księgach handlowych: okres obrotowy), który już się
zakończył albo kończy w wybranym miesiącu. Ta funkcja nic nie liczy i nie zapisuje.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import ksiegi_dokumenty, zamkniecie_okresu

_OKRES = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


@dataclass(frozen=True)
class RokRozliczany:
    od: date
    do: date
    etykieta: str
    okres_id: int | None


def _rozbij(okres: str) -> tuple[int, int]:
    trafienie = _OKRES.fullmatch(okres)
    if trafienie is None:
        raise NieprawidloweDaneError(
            f"Miesiąc „{okres}” zapisz jako RRRR-MM, np. 2026-11.", kod="okres.zly"
        )
    return int(trafienie.group(1)), int(trafienie.group(2))


def _ostatni_dzien(okres: str) -> date:
    rok, miesiac = _rozbij(okres)
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def sasiedni(okres: str, o_ile: int) -> str:
    """Miesiąc `o_ile` miesięcy od `okres` (RRRR-MM), z przejściem przez koniec roku."""
    rok, miesiac = _rozbij(okres)
    rok_wynikowy, indeks = divmod(rok * 12 + (miesiac - 1) + o_ile, 12)
    return f"{rok_wynikowy:04d}-{indeks + 1:02d}"


def miesiac_domyslny(dzisiaj: date, start: date | None = None) -> str:
    """Poprzedni miesiąc kalendarzowy jako RRRR-MM; gdy `start` jest późniejszy, miesiąc startu."""
    poprzedni = sasiedni(f"{dzisiaj.year:04d}-{dzisiaj.month:02d}", -1)
    if start is None:
        return poprzedni
    miesiac_startu = f"{start.year:04d}-{start.month:02d}"
    return max(poprzedni, miesiac_startu)


def miesiac_startowy(cfg: Konfiguracja, dzisiaj: date) -> str:
    """Miesiąc, który okno i strona pokazują bez wyboru. Brak daty startu to brak dolnej granicy."""
    try:
        start: date | None = cfg.data_rozpoczecia
    except KonfiguracjaError:
        start = None
    return miesiac_domyslny(dzisiaj, start)


def rok_rozliczany(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str, dzisiaj: date
) -> RokRozliczany | None:
    """Ostatni rok (okres obrotowy w księgach handlowych), który nie kończy się po
    końcu miesiąca `okres` ani po `dzisiaj`. `None`, gdy taki rok kończy się przed
    początkiem działalności."""
    granica = min(_ostatni_dzien(okres), dzisiaj)
    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return _okres_obrotowy(cfg, conn, granica)
    rok = granica.year if granica == date(granica.year, 12, 31) else granica.year - 1
    koniec = date(rok, 12, 31)
    if koniec < cfg.data_rozpoczecia:
        return None
    return RokRozliczany(od=date(rok, 1, 1), do=koniec, etykieta=str(rok), okres_id=None)


def _okres_obrotowy(cfg: Konfiguracja, conn: sqlite3.Connection, granica: date) -> RokRozliczany | None:
    okres = zamkniecie_okresu.okres_obrotowy_miesiaca(conn, f"{granica.year:04d}-{granica.month:02d}")
    if okres is None:
        return None
    if okres.data_do > granica:
        # Okres wciąż trwa w tym miesiącu: rozliczany jest poprzedni, już zakończony.
        poprzedni_dzien = okres.data_od.replace(day=1).toordinal() - 1
        miesiac_przed = date.fromordinal(poprzedni_dzien)
        okres = zamkniecie_okresu.okres_obrotowy_miesiaca(
            conn, f"{miesiac_przed.year:04d}-{miesiac_przed.month:02d}"
        )
        if okres is None:
            return None
    if okres.data_do < cfg.data_rozpoczecia:
        return None
    return RokRozliczany(od=okres.data_od, do=okres.data_do, etykieta=okres.nazwa, okres_id=okres.id)
