"""Dane wysyłki plików do kopii zdalnej: wynik, potwierdzenie i podgląd."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WyslijPliki:
    """Wysyłka plików nie ma pól: katalogi bierze z `[sciezki]` configu firmy."""


@dataclass(frozen=True, slots=True)
class WyslanyKatalog:
    cel: str
    katalog: str
    plikow: int
    bajtow: int


@dataclass(frozen=True, slots=True)
class WynikWysylkiPlikow:
    wyslane: tuple[WyslanyKatalog, ...]
    pominiete: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WyslijKopiePotwierdzona:
    """Kopia wskazana numerem albo nowa, gdy numer jest pusty. Potwierdzenie nie ma `raz_dziennie`."""

    kopia_id: int | None = None


@dataclass(frozen=True, slots=True)
class PodgladWysylki:
    """Co użytkownik widzi przed potwierdzeniem. Skrót tego obiektu idzie do sprawdzenia przy zapisie."""

    skutki: tuple[str, ...]
    kopia: str
    sha256: str
    cele: str
    katalogi: str
