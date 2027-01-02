"""Wynik rejestrowych danych spółki z o.o.: ślad reguły i zdanie dla użytkownika. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class WynikRejestru:
    obliczenie: Obliczenie
    zdanie: str
