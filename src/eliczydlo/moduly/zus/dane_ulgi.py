"""Dane ulgi na start, składek preferencyjnych i okien ulg: wejście reguł, polecenie zapisu i odczyt okna."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.zus.dane_kartoteka import RodzajUlgi
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu


@dataclass(frozen=True, slots=True)
class DaneKoncaUlgi:
    # Dla ulgi na start to dzień podjęcia działalności, dla preferencji dzień objęcia ubezpieczeniami.
    rodzaj_ulgi: RodzajUlgi
    liczona_od: date


@dataclass(frozen=True, slots=True)
class DaneUlgiNaStart:
    rodzaj: RodzajTytulu
    poczatek_dzialalnosci: date
    pierwsza_dzialalnosc: bool | None
    koniec_poprzedniej_dzialalnosci: date | None
    praca_dla_bylego_pracodawcy: bool | None
    ubezpieczenie_rolnicze_art_5a: bool | None
    # None znaczy, że osoba jeszcze nie została zgłoszona do ubezpieczeń społecznych.
    objecie_ubezpieczeniami_od: date | None


@dataclass(frozen=True, slots=True)
class DanePreferencji:
    rodzaj: RodzajTytulu
    poczatek_dzialalnosci: date
    objecie_ubezpieczeniami_od: date
    pierwsza_dzialalnosc: bool | None
    koniec_poprzedniej_dzialalnosci: date | None
    inna_dzialalnosc_trwa: bool
    praca_dla_bylego_pracodawcy: bool | None


@dataclass(frozen=True, slots=True)
class ZapiszUlge:
    id: int | None
    okres_id: int
    rodzaj: RodzajUlgi
    od: date
    do: date | None
    poczatek_dzialalnosci: date
    pierwsza_dzialalnosc: bool | None
    koniec_poprzedniej: date | None
    byly_pracodawca: bool | None
    rolnik_art_5a: bool | None
    podstawa_prawna: str


@dataclass(frozen=True, slots=True)
class OknoUlgi:
    id: int
    rodzaj: RodzajUlgi
    od: date
    # Koniec po przycięciu: wiersz bez końca kończy się przed pierwszym dniem po ulgi.
    do: date | None


@dataclass(frozen=True, slots=True)
class WierszUlgi:
    # Wiersz `ulga_skladkowa` tak, jak go zapisano, bez przycięcia końca.
    id: int
    okres_id: int
    rodzaj: RodzajUlgi
    od: date
    do: date | None
    liczona_od: date | None
    pierwsza_dzialalnosc: bool | None
    koniec_poprzedniej: date | None
    byly_pracodawca: bool | None
    rolnik_art_5a: bool | None
