"""Dane sprawdzenia nowej wersji: polecenie bez pól i wynik dla okna, strony i konsoli."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SprawdzWersje:
    """Sprawdzenie nie ma pól: porównuje wersję programu z najnowszym wydaniem."""


@dataclass(frozen=True, slots=True)
class WynikWersji:
    lokalna: str
    najnowsza: str
    jest_nowa: bool
    adres: str
    co_dalej: str
