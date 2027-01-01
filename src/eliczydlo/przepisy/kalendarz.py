"""Dni wolne od pracy i dni robocze.

Święta są z art. 1 pkt 1 ustawy o dniach wolnych od pracy. Niedziel z pkt 2 do zbioru
nie wpisuje się, bo dzień tygodnia sprawdza `czy_roboczy`. Sobota nie jest dniem roboczym.
"""

import functools
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.silnik.podstawa import Podstawa

# Stałe święta z art. 1 pkt 1 lit. a, b, e, f, i, j, k, l i m. Ruchome są liczone od Wielkanocy.
_STALE_SWIETA: tuple[tuple[int, int], ...] = (
    (1, 1),
    (1, 6),
    (5, 1),
    (5, 3),
    (8, 15),
    (11, 1),
    (11, 11),
    (12, 25),
    (12, 26),
)


def _wielkanoc(rok: int) -> date:
    """Niedziela Wielkanocna w kalendarzu gregoriańskim (algorytm Meeusa)."""
    a = rok % 19
    b, c = divmod(rok, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    miesiac, dzien = divmod(h + l - 7 * m + 114, 31)
    return date(rok, miesiac, dzien + 1)


@dataclass(frozen=True, slots=True)
class DzienWolny:
    """Dzień wolny dołożony rozporządzeniem do świąt z ustawy."""

    dzien: date
    podstawa: Podstawa


# Pusta, bo w przeczytanych aktach nie ma takiego dnia. Nowy dzień to jeden wiersz z numerem rozporządzenia.
# Rozporządzenia wydaje się w stanie zagrożenia epidemicznego, na podstawie art. 1a ust. 1 ustawy o dniach
# wolnych od pracy.
DNI_Z_ROZPORZADZEN: tuple[DzienWolny, ...] = ()


@functools.cache
def _swieta_ustawowe(rok: int) -> frozenset[date]:
    wielkanoc = _wielkanoc(rok)
    swieta = {date(rok, miesiac, dzien) for miesiac, dzien in _STALE_SWIETA}
    # Wigilia jest dniem wolnym od 2025 r. (ustawa z 6.12.2024, wejście w życie 1.02.2025).
    if rok >= 2025:
        swieta.add(date(rok, 12, 24))
    swieta.add(wielkanoc)
    swieta.add(wielkanoc + timedelta(days=1))
    swieta.add(wielkanoc + timedelta(days=49))
    swieta.add(wielkanoc + timedelta(days=60))
    return frozenset(swieta)


def dni_wolne(rok: int) -> frozenset[date]:
    # Krotka czytana przy każdym wywołaniu, a nie w pamięci podręcznej, żeby jej zmiana działała od razu.
    dodatkowe = frozenset(wolny.dzien for wolny in DNI_Z_ROZPORZADZEN if wolny.dzien.year == rok)
    return _swieta_ustawowe(rok) | dodatkowe


def czy_roboczy(dzien: date) -> bool:
    return dzien.weekday() < 5 and dzien not in dni_wolne(dzien.year)


def nastepny_roboczy(dzien: date) -> date:
    wynik = dzien
    while not czy_roboczy(wynik):
        wynik += timedelta(days=1)
    return wynik


def poprzedni_roboczy(dzien: date) -> date:
    wynik = dzien
    while not czy_roboczy(wynik):
        wynik -= timedelta(days=1)
    return wynik
