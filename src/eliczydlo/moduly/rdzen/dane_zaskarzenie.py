"""Dane zaskarżenia uchwały wspólników i wpisu uchwały do księgi protokołów. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.rdzen.dane_uchwaly import RodzajUchwaly


@dataclass(frozen=True, slots=True)
class DaneZaskarzenia:
    """Wejście reguły. Dzień uchwały bierze usługa z zapisu uchwały, wiadomość z polecenia."""

    uchwala: date
    wiadomosc: date


@dataclass(frozen=True, slots=True)
class SprawdzZaskarzenie:
    uchwala_id: int
    wiadomosc: date


@dataclass(frozen=True, slots=True)
class WpiszDoKsiegi:
    uchwala_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class PodgladKsiegi:
    """Co zostanie wpisane do księgi: rodzaj uchwały i dzień wpisu, bo wpisu nie zmienia się bez cofnięcia uchwały."""

    rodzaj: RodzajUchwaly
    dzien: date
