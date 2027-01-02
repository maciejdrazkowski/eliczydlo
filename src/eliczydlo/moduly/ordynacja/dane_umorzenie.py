"""Umorzenie zaległości: wejście usług, wiersz kartoteki i wynik operacji. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a


class ZrodloUmorzenia(Enum):
    # Art. 67a § 1 pkt 3 i § 3 OP: decyzja organu albo milczące załatwienie wniosku.
    DECYZJA = "decyzja"
    MILCZACO = "milczaco"


@dataclass(frozen=True, slots=True)
class ZapiszUmorzenie:
    zobowiazanie: Zobowiazanie67a
    # RRRR-MM, a dla rozliczeń rocznych RRRR.
    okres: str
    # `None` znaczy firmę albo właściciela JDG.
    wspolnik_id: str | None
    zrodlo: ZrodloUmorzenia
    # Dzień decyzji albo dzień załatwienia milcząco.
    skutek: date
    naleznosc: Decimal
    odsetki: Decimal
    uwagi: str | None
    # Jedyny wspólnik spółki z o.o., który nie ma `wspolnik_id`. Dotyczy tylko składek.
    osoba_id: int | None = None


@dataclass(frozen=True, slots=True)
class WycofajUmorzenie:
    umorzenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazUmorzenia:
    zobowiazanie: Zobowiazanie67a
    # RRRR-MM, a dla rozliczeń rocznych RRRR.
    okres: str
    wspolnik_id: str | None = None
    osoba_id: int | None = None


@dataclass(frozen=True, slots=True)
class Umorzenie:
    """Wiersz kartoteki umorzeń tak jak czyta go baza. Kwoty w złotych."""

    id: int
    zobowiazanie: Zobowiazanie67a
    okres: str
    osoba_id: int | None
    zrodlo: ZrodloUmorzenia
    skutek: date
    naleznosc: Decimal
    odsetki: Decimal


@dataclass(frozen=True, slots=True)
class WynikUmorzen:
    wiersze: tuple[Umorzenie, ...]


@dataclass(frozen=True, slots=True)
class WynikZapisuUmorzenia:
    # Numer wpisu, po którym operacja cofnięcia go znajduje.
    id: int
    zdanie: str
