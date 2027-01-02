"""Dane obciążeń udziałów: zastaw albo użytkowanie części udziałów wspólnika na rzecz jednej osoby.

Liczba to udziały, a nie kwota, więc w danych nie ma `Decimal`. Okno obowiązuje od dnia początku do dnia końca, włącznie z obu dniami.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from eliczydlo.silnik.okres import Okno


class Obciazenie(Enum):
    ZASTAW = "zastaw"
    UZYTKOWANIE = "uzytkowanie"


@dataclass(frozen=True, slots=True)
class ZapiszObciazenie:
    udzialowiec_id: int
    rodzaj: Obciazenie
    na_rzecz: str
    liczba: int
    prawo_glosu: bool
    od: date


@dataclass(frozen=True, slots=True)
class ZakonczObciazenie:
    id: int
    ostatni_dzien: date


@dataclass(frozen=True, slots=True)
class StanObciazenia:
    id: int
    udzialowiec_id: int
    nazwa: str
    rodzaj: Obciazenie
    na_rzecz: str
    liczba: int
    prawo_glosu: bool
    okno: Okno
