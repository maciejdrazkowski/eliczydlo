"""Dane przekształcenia JDG w spółkę z o.o.: wejście reguły, polecenia zapisu, poprawy i cofnięcia oraz odczyty."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class DanePrzeksztalcenia:
    """Wejście reguły: czy prawo działalności da się kontynuować w spółce."""

    kontynuacja_dozwolona: bool


@dataclass(frozen=True, slots=True)
class Przeksztalc:
    """Zapis przekształcenia. `nip_spolki` to `None`, gdy spółki nie ma jeszcze w programie."""

    dzien_wpisu: date
    kontynuacja_dozwolona: bool
    nip_spolki: str | None


@dataclass(frozen=True, slots=True)
class WynikPrzeksztalcenia:
    """Daty i ustalenia przekształcenia. Podgląd daje `zdarzenie_id=0`, bo nic nie zostaje zapisane."""

    zdarzenie_id: int
    ostatni_dzien_jdg: date
    pierwszy_dzien_spolki: date
    # `None` znaczy, że program nie sprawdził prawa dla tak dawnej daty, a nie że prawo nie przechodzi.
    prawo_przechodzi: bool | None
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CofnijPrzeksztalcenie:
    zdarzenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PoprawPrzeksztalcenie:
    zdarzenie_id: int
    dzien_wpisu: date
    kontynuacja_dozwolona: bool
    powod: str


@dataclass(frozen=True, slots=True)
class Przeksztalcenie:
    """Czynny zapis przekształcenia z dniem wpisu i NIP-em spółki, jeśli został podany."""

    zdarzenie_id: int
    dzien_wpisu: date
    nip_spolki: str | None


@dataclass(frozen=True, slots=True)
class ZapiszPochodzenie:
    nip_jdg: str


@dataclass(frozen=True, slots=True)
class Pochodzenie:
    nip_jdg: str
