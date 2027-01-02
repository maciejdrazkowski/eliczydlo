"""Typy „Sprawdź pomysł”: wiersz listy, wynik wyszukiwania i szczegóły jednego sposobu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.doradca.dane_sposoby import Zakladka


@dataclass(frozen=True, slots=True)
class PokazPomysly:
    # Pusta fraza daje wszystkie sposoby, a `zakladka` None pokazuje obie części.
    szukaj: str
    zakladka: Zakladka | None
    wszystkie: bool
    dzien: date | None


@dataclass(frozen=True, slots=True)
class WierszPomyslu:
    id: int
    kod: str
    nazwa: str
    etykieta: str
    zdanie: str
    komunikat: str
    dotyczy: str
    zakladka: Zakladka


@dataclass(frozen=True, slots=True)
class WynikPomyslow:
    wiersze: tuple[WierszPomyslu, ...]
    ile_mozna: int
    ile_uwazaj: int
    ile_innych: int
    zdanie: str
    sprawdzono_od: date | None
    forma_nieznana: bool
    zastrzezenie: str

    @property
    def uwagi(self) -> tuple[str, ...]:
        # Lista operacji czyta `uwagi`, a zdanie o wyniku jest jedyną uwagą, którą pokazuje.
        return (self.zdanie,) if self.zdanie else ()


@dataclass(frozen=True, slots=True)
class PokazPomysl:
    kod: str
    dzien: date | None


@dataclass(frozen=True, slots=True)
class PozycjaPomyslu:
    tekst: str
    zrodlo: str


@dataclass(frozen=True, slots=True)
class CzescPomyslu:
    tytul: str
    pozycje: tuple[PozycjaPomyslu, ...]


@dataclass(frozen=True, slots=True)
class PrzepisPomyslu:
    nazwa: str
    tresc: str


@dataclass(frozen=True, slots=True)
class KartaPomyslu:
    kod: str
    nazwa: str
    tytul_karty: str
    adres: str


@dataclass(frozen=True, slots=True)
class SzczegolyPomyslu:
    id: int
    kod: str
    nazwa: str
    etykieta: str
    zdanie: str
    komunikat: str
    dotyczy: str
    czesci: tuple[CzescPomyslu, ...]
    przepisy: tuple[PrzepisPomyslu, ...]
    karty: tuple[KartaPomyslu, ...]
    sprawdzono: date
    zastrzezenie: str
