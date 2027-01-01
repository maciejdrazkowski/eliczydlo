"""Dane zapisu haseł: rodzaj hasła, wejście zapisu i wynik, który pokazuje wpis do `secrets.toml`."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto


class RodzajHasla(Enum):
    P12_TEST = auto()
    P12_DEMO = auto()
    P12_PROD = auto()
    SMTP = auto()


# Nazwa w magazynie haseł. Wpis DPAPI dostaje koniec `_dpapi`, więc nazwa jest ta sama w obu źródłach.
NAZWY_W_MAGAZYNIE: dict[RodzajHasla, str] = {
    RodzajHasla.P12_TEST: "haslo_p12_test",
    RodzajHasla.P12_DEMO: "haslo_p12_demo",
    RodzajHasla.P12_PROD: "haslo_p12_prod",
    RodzajHasla.SMTP: "haslo_smtp",
}


@dataclass(frozen=True, slots=True)
class ZapiszHaslo:
    rodzaj: RodzajHasla
    haslo: str


@dataclass(frozen=True, slots=True)
class WynikHasla:
    # Prawda tylko, gdy hasło trafiło do portfela. Przy DPAPI program daje wpis, a plik wpisuje właściciel.
    zapisano: bool
    # Zaszyfrowana linia do `secrets.toml` albo pusty tekst, gdy hasło jest w portfelu.
    wpis: str
    co_dalej: str
