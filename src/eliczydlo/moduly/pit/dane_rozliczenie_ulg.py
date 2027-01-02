"""Rozliczenie ulg roku: pytania o ulgi i doliczenia, pozycje zeznania, polecenia zapisu i cofnięcia oraz wynik liczenia."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.pit.dane_ulgi import ResztaUlgi
from eliczydlo.moduly.pit.dane_ulgi_firmy import RodzajUlgi
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class PytanieUlgi:
    rodzaj: RodzajUlgi
    rok: int
    wspolnik_id: str | None
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal


@dataclass(frozen=True, slots=True)
class PytanieDoliczen:
    rok: int
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class PozycjaUlgi:
    rodzaj: RodzajUlgi
    dochod_dostepny: Decimal
    dochod_z_dzialalnosci: Decimal


@dataclass(frozen=True, slots=True)
class RozliczenieUlg:
    rok: int
    wspolnik_id: str | None
    pozycje: tuple[PozycjaUlgi, ...]


@dataclass(frozen=True, slots=True)
class KwotaUlgi:
    # Całe odliczenie ulgi w roku, razem z resztami z lat wcześniejszych.
    rodzaj: RodzajUlgi
    odliczenie: Decimal


@dataclass(frozen=True, slots=True)
class CofnijRozliczenieUlg:
    rok: int
    wspolnik_id: str | None
    powod: str


@dataclass(frozen=True, slots=True)
class LiczenieUlgi:
    # `reszty` idą do reguły w tej samej kolejności, w jakiej zapis czyta `odliczenie_reszty.{i}`.
    # `lata_kwot` to rok liczenia każdej kwoty bieżącej `do_zapisu.{j}`, w kolejności reguły.
    obliczenie: Obliczenie
    reszty: tuple[ResztaUlgi, ...]
    lata_kwot: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CzescDoliczenia:
    # Część doliczenia z jednego roku odliczenia. `po_terminie` jest prawdą tylko przy przedsięwzięciu po terminie,
    # a pozostałe części to zwrot wydatków albo odliczenie, którego warunek nie został spełniony.
    rodzaj: RodzajUlgi
    rok_odliczenia: int
    kwota: Decimal
    po_terminie: bool
