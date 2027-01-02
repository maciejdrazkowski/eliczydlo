"""Dane JPK_EWP: wejście reguły obowiązku, polecenie przygotowania pliku, wiersz pliku i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres


class CelJpk(Enum):
    # Wartości zgodne z elementem CelZlozenia w schemacie JPK_EWP(4) 1-0.
    NA_ZADANIE = 0
    PIERWSZE = 1
    KOREKTA = 2


class MiejsceUrzedu(Enum):
    ZAMIESZKANIE = "zamieszkanie"
    MIEJSCE_PROWADZENIA = "miejsce_prowadzenia"
    SIEDZIBA = "siedziba"
    ZAMIESZKANIE_WSPOLNIKA = "zamieszkanie_wspolnika"


@dataclass(frozen=True, slots=True)
class DaneJpkEwp:
    rok: Okres
    # Czy w roku był JPK_V7M, czyli czy podatnik płacił VAT miesięcznie.
    vat_miesieczny: bool
    # Tylko spółka: liczba miejsc prowadzenia ewidencji. U JDG `None`.
    miejsca: int | None
    # Tylko spółka: czy pierwsze zdanie ustępu 13 wskazuje urząd. U JDG `None`.
    miejsce_ustalone: bool | None


@dataclass(frozen=True, slots=True)
class PrzygotujJpkEwp:
    okres: Okres
    cel: CelJpk
    kasowy_pit: bool
    kod_urzedu: str
    email: str | None = None
    miejsca: int | None = None
    miejsce_ustalone: bool | None = None
    powod_korekty: str | None = None


@dataclass(frozen=True, slots=True)
class WierszEwp:
    lp: int
    data_wpisu: date
    data_uzyskania: date
    numer_dowodu: str
    nr_ksef: str | None
    kraj: str | None
    identyfikator: str | None
    kwota: Decimal
    # Stawka jako ułamek, tak jak w ewidencji (0,085 to 8,5 %).
    stawka: Decimal


@dataclass(frozen=True, slots=True)
class PodgladJpkEwp:
    okres: Okres
    cel: CelJpk
    wiersze: int
    suma: Decimal
    urzad: MiejsceUrzedu
    termin: date | None
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WydanyJpkEwp:
    deklaracja_id: int
    plik_id: int
    nazwa: str
    sha256: str
    wiersze: int
    suma: Decimal
    uwagi: tuple[str, ...]
