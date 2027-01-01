"""Dane kartoteki kontrahentów: kształty wejść, wyników i wierszy. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Kontrahent:
    """Wiersz kartoteki. `kraj` i `numer` to części `identyfikator`, a przy wpisie bez numeru `numer` jest pusty."""

    id: int
    nip: str | None
    identyfikator: str
    kraj: str
    numer: str
    nazwa: str | None
    adres: str | None
    powiazany: bool | None
    wycofany: bool


@dataclass(frozen=True, slots=True)
class DodajKontrahenta:
    """Kraj PL wymaga NIP-u, inny kraj numeru zagranicznego, a `bez_numeru` tworzy osobę bez żadnego numeru."""

    nip: str | None
    kraj: str
    numer_zagraniczny: str | None
    nazwa: str
    adres: str | None
    powiazany: bool | None
    bez_numeru: bool = False


@dataclass(frozen=True, slots=True)
class ZmienKontrahenta:
    """Numer kontrahenta się nie zmienia. Błędny wpis wycofuje się i dodaje nowy."""

    id: int
    nazwa: str
    adres: str | None
    powiazany: bool | None


@dataclass(frozen=True, slots=True)
class WycofajKontrahenta:
    id: int


@dataclass(frozen=True, slots=True)
class PrzywrocKontrahenta:
    id: int


@dataclass(frozen=True, slots=True)
class PokazKontrahentow:
    z_wycofanymi: bool


@dataclass(frozen=True, slots=True)
class ListaKontrahentow:
    wiersze: tuple[Kontrahent, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZnajdzKontrahentow:
    tekst: str
    limit: int


@dataclass(frozen=True, slots=True)
class TrafienieKontrahenta:
    """Pusta nazwa w kartotece pokazuje się jako identyfikator, żeby wynik nie był pusty."""

    id: int
    nazwa: str
    nip: str | None
