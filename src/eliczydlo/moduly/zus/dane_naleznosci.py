"""Dane należności ZUS: przedawnienie składek i decyzji osoby trzeciej oraz zwrot nienależnie opłaconych składek."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajNaleznosci(Enum):
    # Składki biegną od dnia po terminie płatności, a należność z decyzji osoby trzeciej od końca roku decyzji.
    SKLADKI = auto()
    DECYZJA_OSOBY_TRZECIEJ = auto()


@dataclass(frozen=True, slots=True)
class DanePrzedawnienia:
    rodzaj: RodzajNaleznosci
    # Termin płatności składek albo dzień decyzji, zależnie od rodzaju należności.
    dzien_odniesienia: date
    na_dzien: date
    zawieszenia: tuple[Okres, ...]
    # Bieg rozpoczęty od nowa po przerwaniu zastępuje początek wynikający z terminu albo decyzji.
    bieg_na_nowo: date | None
    # Zabezpieczona hipoteką albo zastawem nie przedawnia się, więc nie ma dnia końca.
    zabezpieczona: bool


@dataclass(frozen=True, slots=True)
class DaneZwrotu:
    oplacono: date
    # Przedawnienie prawa do zwrotu biegnie od zawiadomienia, a bez niego od opłacenia składek.
    zawiadomiono: date | None
    wniosek: date | None
    zwrocono: date | None
    zawieszenia: tuple[Okres, ...]
    na_dzien: date
