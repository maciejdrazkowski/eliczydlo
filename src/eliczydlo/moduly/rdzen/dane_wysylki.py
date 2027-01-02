"""Dane wysyłek: próba zapisana przed wysłaniem i kształt odczytu listy prób.

Wysyłka nie trzyma adresów odbiorców. Kolumna `odbiorcy` jest potrzebna tylko do podpowiedzi przy
następnej wysyłce e-mailem, więc czyta ją usługa.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Wysylka:
    id: int
    kanal: str
    srodowisko: str
    rodzaj: str
    deklaracja_id: int | None
    plik_id: int | None
    rozpoczeto: datetime
    wyslano: datetime | None
    numer_referencyjny: str | None
    zakonczono: datetime | None
    wynik: str | None
    komunikat: str | None


@dataclass(frozen=True, slots=True)
class PokazWysylki:
    tylko_otwarte: bool


@dataclass(frozen=True, slots=True)
class ListaWysylek:
    wiersze: tuple[Wysylka, ...]
    uwagi: tuple[str, ...]
