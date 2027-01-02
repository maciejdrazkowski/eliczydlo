"""Dane listy zmian firmy i wycofania ostatniej zmiany: zapytania, wiersze, podglądy i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.rdzen.dane_firma import ZmianaDanych


@dataclass(frozen=True, slots=True)
class PokazZmiany:
    """Lista zmian obejmuje całą firmę, więc zapytanie nie ma parametrów."""


@dataclass(frozen=True, slots=True)
class WierszZmiany:
    """`id` to numer oświadczenia `rdzen.zmiana_firmy`, które zapisało zmianę."""

    id: int
    zmiana: ZmianaDanych
    od: date
    gdzie: str
    termin: date | None
    zdanie: str
    ostatnia: bool


@dataclass(frozen=True, slots=True)
class ListaZmian:
    wiersze: tuple[WierszZmiany, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WycofajZmiane:
    zmiana_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladWycofania:
    zmiana: ZmianaDanych
    od: date
    jest: str
    wroci: str
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WycofanaZmiana:
    """`id` to numer wycofanej zmiany, a `wroci` opisuje wartość, która wróciła."""

    id: int
    wroci: str
