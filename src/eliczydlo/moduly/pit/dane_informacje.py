"""Informacje o dochodach z PIT-11, PIT-11A i PIT-40A: rodzaje, źródła, wpisy i zestawienie roku."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class RodzajInformacji(Enum):
    PIT_11 = "PIT-11"
    PIT_11A = "PIT-11A"
    PIT_40A = "PIT-40A"


class ZrodloInformacji(Enum):
    STOSUNEK_PRACY = "stosunek_pracy"
    DZIALALNOSC_OSOBISTA = "dzialalnosc_osobista"
    EMERYTURA_RENTA = "emerytura_renta"
    # Zasiłki z ubezpieczenia społecznego są wprost wymienione w ustawie, więc nie mają osobnego źródła.
    INNE_ZRODLA = "inne_zrodla"


@dataclass(frozen=True, slots=True)
class KwotyInformacji:
    przychod: Decimal
    koszty: Decimal


@dataclass(frozen=True, slots=True)
class DaneDochoduZInformacji:
    # Pozycje jednego źródła; pusta krotka znaczy, że nic nie wpisano.
    zrodlo: ZrodloInformacji
    pozycje: tuple[KwotyInformacji, ...]


@dataclass(frozen=True, slots=True)
class DodajInformacje:
    rok: int
    rodzaj: RodzajInformacji
    platnik_nazwa: str
    platnik_nip: str
    zrodlo: ZrodloInformacji
    # Przychód razem z przychodem zwolnionym, więc `zwolnione` jest jego częścią, nie dodatkiem.
    przychod: Decimal
    koszty: Decimal
    zaliczka: Decimal
    skladki_spoleczne: Decimal
    # Przychód zwolniony (powrót, rodzina 4+, senior); None znaczy brak odpowiedzi.
    zwolnione: Decimal | None
    uwagi: str | None
    wspolnik_id: str | None = None


@dataclass(frozen=True, slots=True)
class InformacjaPit:
    id: int
    rok: int
    rodzaj: RodzajInformacji
    platnik_nazwa: str
    platnik_nip: str
    zrodlo: ZrodloInformacji
    przychod: Decimal
    koszty: Decimal
    # Dochód przed zwolnieniem, może być ujemny.
    dochod: Decimal
    zaliczka: Decimal
    skladki_spoleczne: Decimal
    zwolnione: Decimal | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class ZestawienieZrodla:
    # Numer wiersza w kolejności źródeł, zawsze od 1.
    id: int
    zrodlo: ZrodloInformacji
    przychod: Decimal
    koszty: Decimal
    dochod: Decimal
    strata: Decimal
    zaliczka: Decimal
    skladki_spoleczne: Decimal
    zwolnione: Decimal | None


@dataclass(frozen=True, slots=True)
class ZestawienieInformacji:
    rok: int
    wiersze: tuple[ZestawienieZrodla, ...]
    razem_dochody: Decimal
    razem_straty: Decimal
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OdczytRoku:
    rok: int
    wspolnik_id: str | None = None


@dataclass(frozen=True, slots=True)
class WycofajInformacje:
    id: int


@dataclass(frozen=True, slots=True)
class WynikInformacji:
    # Numer potrzebny do cofnięcia: operacja cofnięcia czyta pole `id` z wyniku.
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class ListaInformacji:
    # Wynik listy niesie `wiersze`, jak każdy WynikLista, a `uwagi` to ostrzeżenia o zapisanych danych.
    wiersze: tuple[InformacjaPit, ...]
    uwagi: tuple[str, ...] = ()
