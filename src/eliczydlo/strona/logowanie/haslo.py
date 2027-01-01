"""Skrót hasła (argon2id, biblioteka `argon2-cffi` z pliku lock).

Parametry są takie jak w dotychczasowym programie, więc hasła zapisane starym poleceniem
dalej się zgadzają. Parametry siedzą w samym skrócie, więc zmiana tych stałych nie psuje
zapisanych haseł. Zły skrót w bazie to ten sam wynik co złe hasło: odmowa, nie błąd programu.
"""

from __future__ import annotations

import functools
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from eliczydlo.silnik.odmowa import Odmowa

#: Minimalna długość hasła konta strony. Hasło to pierwsza bariera przed zgadywaniem.
MIN_DLUGOSC = 12

_HASZER = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)


def sprawdz_sile(haslo: str) -> None:
    """Odmowa, gdy hasło jest za krótkie albo ma spacje na brzegach."""
    if len(haslo) < MIN_DLUGOSC:
        raise Odmowa(
            kod="konto.haslo",
            komunikat=f"Hasło ma mieć co najmniej {MIN_DLUGOSC} znaków.",
            co_dalej="Wpisz dłuższe hasło.",
            pole="haslo",
        )
    if haslo != haslo.strip():
        raise Odmowa(
            kod="konto.haslo",
            komunikat="Hasło nie może zaczynać się ani kończyć spacją.",
            co_dalej="Usuń spacje z początku i końca hasła.",
            pole="haslo",
        )


def skrot(tekst: str) -> str:
    return _HASZER.hash(tekst)


def zgodne(skrot_hasla: str, tekst: str) -> bool:
    try:
        return _HASZER.verify(skrot_hasla, tekst)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


@functools.cache
def _skrot_atrapy() -> str:
    # Skrót losowego tekstu, którego nikt nie zna. Liczy się tylko jego koszt, nie wynik.
    return _HASZER.hash(secrets.token_urlsafe(32))


def wyrownaj(tekst: str) -> None:
    """Liczy tyle samo co sprawdzenie hasła przy istniejącym koncie, a wynik wyrzuca.

    Bez tego odpowiedź dla nieistniejącego loginu byłaby o jeden argon2 szybsza i zdradzałaby, czy konto istnieje.
    """
    zgodne(_skrot_atrapy(), tekst)
