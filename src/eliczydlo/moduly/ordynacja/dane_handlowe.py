"""Wspólne dane transakcji handlowych: rodzaj dłużnika, od którego zależy limit terminu zapłaty."""

from __future__ import annotations

from enum import Enum, auto


class RodzajDluznika(Enum):
    # Prywatna przychodnia albo prywatny szpital to zwykła firma, więc dostaje limit firmy.
    NIEPUBLICZNY = auto()
    PUBLICZNY = auto()
    # Publiczny podmiot leczniczy ma osobny limit, bo ustawa daje mu dłuższy termin niż pozostałym podmiotom publicznym.
    PUBLICZNY_LECZNICZY = auto()
