"""Dane listy kopii: pokazanie listy, wiersz kopii i stan listy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class PokazKopie:
    """Bez pól: lista bierze katalog kopii i wpisy z otwartej firmy."""


@dataclass(frozen=True, slots=True)
class WierszKopii:
    """Jedna kopia na liście.

    `id` to numer wpisu w `kopia_zapasowa`. Ujemny numer oznacza plik, który nie ma wpisu.
    `wyslano` to nazwy celów po przecinku, a pusty tekst znaczy, że kopia nigdzie nie doszła.
    `powod_blokady` to powód, dla którego wysyłki nie da się zrobić. Pusty tekst znaczy, że jest dostępna.
    """

    id: int
    nazwa: str
    wykonano: datetime
    rozmiar: int | None
    na_dysku: bool
    wyslano: str
    powod_blokady: str


@dataclass(frozen=True, slots=True)
class StanKopii:
    wiersze: tuple[WierszKopii, ...]
    uwagi: tuple[str, ...]
    ostatnie_odtworzenie: datetime | None
    powod_blokady_wysylki: str
