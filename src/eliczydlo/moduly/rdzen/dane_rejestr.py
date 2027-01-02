"""Dane uzupełniające do urzędu skarbowego i REGON po wpisie do KRS: rodzaje, polecenia i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia
from eliczydlo.silnik.slad import Obliczenie


class PierwszaSprzedaz(Enum):
    # Oświadczenie `vat_rozpoczecie` nie ma żadnego wiersza: dzień sprzedaży nie jest wpisany.
    NIE_WPISANO = auto()
    # Sprzedaż była wcześniej, niż zapisano w oświadczeniu, więc termin liczy się od razu.
    WCZESNIEJ = auto()
    DZIEN = auto()


class ZmianaRegon(Enum):
    DANE_UZUPELNIAJACE = auto()
    DANE_Z_KRS = auto()
    SKRESLENIE = auto()
    INNE_DANE = auto()


@dataclass(frozen=True, slots=True)
class DaneUzupelniajace:
    """Dane reguły: zdarzenia, złożenia i części, które przygotowano. Dzień wpisu to dzień liczenia."""

    wpis_krs: date
    sprzedaz: PierwszaSprzedaz
    pierwsza_czynnosc: date | None
    zlozono_nip: date | None
    zlozono_regon: date | None
    skrocona_nazwa: bool
    rachunki: bool
    miejsca_dzialalnosci: bool
    prowadzacy_ksiegi: bool
    miejsce_dokumentacji: bool
    kontakt: bool


@dataclass(frozen=True, slots=True)
class DaneZmianyRegon:
    zmiana: ZmianaRegon
    dzien: date


@dataclass(frozen=True, slots=True)
class SprawdzDaneUzupelniajace:
    """Polecenie: które części danych uzupełniających są już przygotowane."""

    skrocona_nazwa: bool
    rachunki: bool
    miejsca_dzialalnosci: bool
    prowadzacy_ksiegi: bool
    miejsce_dokumentacji: bool
    kontakt: bool


@dataclass(frozen=True, slots=True)
class SprawdzZmianeRegon:
    zmiana: ZmianaRegon
    dzien: date


@dataclass(frozen=True, slots=True)
class OdnotujRejestr:
    kanal: KanalZlozenia
    dzien: date
    identyfikator: str | None


@dataclass(frozen=True, slots=True)
class WynikRejestru:
    zdanie: str
    obliczenie: Obliczenie
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikZlozenia:
    id: int
    zdanie: str
