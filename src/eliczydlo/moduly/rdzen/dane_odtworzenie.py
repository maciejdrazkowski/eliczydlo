"""Dane próbnego odtworzenia kopii i sprawdzenia integralności: wejścia operacji i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class SprawdzKopie:
    """Kopia z katalogu kopii po samej nazwie. `None` to najnowsza kopia na dysku."""

    nazwa: str | None


@dataclass(frozen=True, slots=True)
class SprawdzPlikKopii:
    """Plik kopii wskazany przez użytkownika, spoza katalogu kopii firmy."""

    sciezka: str


@dataclass(frozen=True, slots=True)
class RoznicaLiczby:
    """Liczba wpisów w tabeli różni się między kopią a księgami. To informacja, a nie usterka."""

    tabela: str
    w_kopii: int
    w_ksiegach: int


@dataclass(frozen=True, slots=True)
class WynikOdtworzenia:
    nazwa: str
    udane: bool
    usterki: tuple[str, ...]
    migracji: int
    nieznane_migracje: tuple[str, ...]
    roznice: tuple[RoznicaLiczby, ...]
    pominiete_tabele: tuple[str, ...]
    porownano: bool
    ostatni_wpis: datetime | None
    nip: str | None


@dataclass(frozen=True, slots=True)
class SprawdzBaze:
    """Bez pól: sprawdza bazę otwartej firmy."""


@dataclass(frozen=True, slots=True)
class WynikIntegralnosci:
    udane: bool
    usterki: tuple[str, ...]
    co_dalej: str
