"""Sumy kontrolne NIP i PESEL oraz data urodzenia i płeć odczytane z PESEL.

Algorytmy są techniczne: wagi i reszta z dzielenia, bez treści aktu. Funkcje nie rzucają wyjątków,
zły numer to zwykłe `False`, a odmowę dla użytkownika zgłasza usługa.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

_WAGI_NIP: tuple[int, ...] = (6, 5, 7, 2, 3, 4, 5, 6, 7)
_WAGI_PESEL: tuple[int, ...] = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)

# Miesiąc w PESEL niesie wiek: dodatek do miesiąca wskazuje stulecie.
_STULECIA: dict[int, int] = {0: 1900, 20: 2000, 40: 2100, 60: 2200, 80: 1800}


@dataclass(frozen=True, slots=True)
class DanePesel:
    data_urodzenia: date
    kobieta: bool


def _same_cyfry(numer: str, dlugosc: int) -> bool:
    # `isdigit` przepuszcza cyfry z innych pism, a w numerze urzędowym są tylko ASCII.
    return len(numer) == dlugosc and numer.isascii() and numer.isdigit()


def sprawdz_nip(nip: str) -> bool:
    if not _same_cyfry(nip, 10):
        return False
    suma = sum(int(cyfra) * waga for cyfra, waga in zip(nip[:9], _WAGI_NIP, strict=True))
    reszta = suma % 11
    # Reszta 10 nie ma cyfry kontrolnej, więc taki NIP nie istnieje.
    if reszta == 10:
        return False
    return reszta == int(nip[9])


def sprawdz_pesel(pesel: str) -> bool:
    return dane_z_pesel(pesel) is not None


def dane_z_pesel(pesel: str) -> DanePesel | None:
    """Data urodzenia i płeć z PESEL, albo `None`, gdy numer jest zły."""
    if not _same_cyfry(pesel, 11):
        return None
    suma = sum(int(cyfra) * waga for cyfra, waga in zip(pesel[:10], _WAGI_PESEL, strict=True))
    if (10 - suma % 10) % 10 != int(pesel[10]):
        return None
    klucz_stulecia, miesiac = int(pesel[2:4]) // 20 * 20, int(pesel[2:4]) % 20
    rok = _STULECIA[klucz_stulecia] + int(pesel[0:2])
    try:
        data = date(rok, miesiac, int(pesel[4:6]))
    except ValueError:
        # Dzień spoza kalendarza, np. 31 lutego, to zły numer.
        return None
    return DanePesel(data_urodzenia=data, kobieta=int(pesel[9]) % 2 == 0)
