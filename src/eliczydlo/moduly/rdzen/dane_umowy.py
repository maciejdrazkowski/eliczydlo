"""Typy umów i polis: kartoteka z terminem, zamknięciem i skanem oraz przypomnienie o końcu umów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from eliczydlo.silnik.pliki import Plik


class RodzajUmowy(Enum):
    UMOWA = "umowa"
    POLISA = "polisa"


@dataclass(frozen=True, slots=True)
class DodajUmowe:
    """Nowa umowa albo polisa. Skan staje się dokumentem rodzaju „inny” przypiętym do tej umowy."""

    rodzaj: RodzajUmowy
    nazwa: str
    kontrahent: str | None
    numer: str | None
    data_wygasniecia: date | None
    bezterminowa: bool
    uwagi: str | None
    skan: Plik | None


@dataclass(frozen=True, slots=True)
class ZmienUmowe:
    """Zmiana danych umowy. Skanu nie rusza, bo skan zmienia się w dokumentach."""

    id: int
    nazwa: str
    kontrahent: str | None
    numer: str | None
    data_wygasniecia: date | None
    bezterminowa: bool
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class ZamknijUmowe:
    id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class OtworzUmowe:
    id: int


@dataclass(frozen=True, slots=True)
class WycofajUmowe:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PrzywrocUmowe:
    id: int


@dataclass(frozen=True, slots=True)
class Umowa:
    id: int
    rodzaj: RodzajUmowy
    nazwa: str
    kontrahent: str | None
    numer: str | None
    data_wygasniecia: date | None
    bezterminowa: bool
    zamknieta_dnia: date | None
    dokument_id: int | None
    uwagi: str | None
    # Wyliczone na dzisiaj: koniec dnia końca jest jeszcze w obowiązywaniu.
    obowiazuje: bool


@dataclass(frozen=True, slots=True)
class PokazUmowy:
    z_zamknietymi: bool


@dataclass(frozen=True, slots=True)
class ListaUmow:
    wiersze: tuple[Umowa, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UstawOstrzezenieUmow:
    dni: int
