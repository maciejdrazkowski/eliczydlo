"""Typy sprawdzeń kontrahentów: polecenia, wyniki i historia wykazu VAT oraz VIES. Bez sieci i bez SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum


class RodzajSprawdzenia(Enum):
    STATUS_VAT = "status_vat"
    RACHUNEK = "rachunek"
    VIES = "vies"


@dataclass(frozen=True, slots=True)
class SprawdzKontrahenta:
    nip: str
    dzien: date
    rachunek: str | None
    faktura_zakupu_id: int | None


@dataclass(frozen=True, slots=True)
class WynikSprawdzenia:
    # Id to wiersz rachunku, a gdy nie podano rachunku, wiersz statusu VAT.
    id: int
    nip: str
    dzien: date
    vat_czynny: bool | None
    w_wykazie: bool | None
    nazwa: str | None
    adres: str | None
    zdanie: str


@dataclass(frozen=True, slots=True)
class SprawdzVies:
    # Z kodem kraju na początku, na przykład DE123456789.
    numer: str


@dataclass(frozen=True, slots=True)
class WynikVies:
    id: int
    numer: str
    dzien: date
    wazny: bool | None
    nazwa: str | None
    adres: str | None
    zdanie: str


@dataclass(frozen=True, slots=True)
class PokazSprawdzenia:
    nip: str


@dataclass(frozen=True, slots=True)
class SprawdzenieKontrahenta:
    id: int
    rodzaj: RodzajSprawdzenia
    na_dzien: date
    rachunek: str | None
    wynik: bool | None
    id_zapytania: str | None
    chwila: datetime | None
    blad: str | None


@dataclass(frozen=True, slots=True)
class HistoriaSprawdzen:
    wiersze: tuple[SprawdzenieKontrahenta, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StanRachunku:
    vat_czynny: bool | None
    w_wykazie: bool | None
