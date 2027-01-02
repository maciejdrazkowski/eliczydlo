"""Dane umów z członkiem zarządu, oświadczeń jedynego wspólnika i zakazu konkurencji. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class FormaCzynnosci(Enum):
    USTNA = "ustna"
    PISEMNA = "pisemna"
    AKT_NOTARIALNY = "akt_notarialny"
    WZORZEC_S24 = "wzorzec_s24"


class Reprezentant(Enum):
    RADA_NADZORCZA = "rada_nadzorcza"
    PELNOMOCNIK_Z_UCHWALY = "pelnomocnik_z_uchwaly"
    ZARZAD = "zarzad"


@dataclass(frozen=True, slots=True)
class DaneUmowyZarzadu:
    """Polecenie sprawdzenia umowy z członkiem zarządu. Podaje je też moduł place."""

    dzien: date
    osoba_id: int
    reprezentant: Reprezentant
    forma: FormaCzynnosci
    wynagrodzenie: Decimal | None
    wynagrodzenie_maks: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneKontroliUmowy:
    """Wejście reguły umowy. `jedyny_wspolnik_i_zarzad` ustala usługa."""

    jedyny_wspolnik_i_zarzad: bool
    reprezentant: Reprezentant
    forma: FormaCzynnosci
    wynagrodzenie: Decimal | None
    wynagrodzenie_maks: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneOswiadczenia:
    """Wejście reguły oświadczenia wspólnika. `jedyny_wspolnik` ustala usługa."""

    jedyny_wspolnik: bool
    forma: FormaCzynnosci


@dataclass(frozen=True, slots=True)
class SprawdzOswiadczenie:
    dzien: date
    forma: FormaCzynnosci


@dataclass(frozen=True, slots=True)
class DaneKonkurencji:
    spolka_osobowa_lub_organ: bool
    udzial: Decimal | None
    powoluje_zarzad: bool
    zgoda: bool


@dataclass(frozen=True, slots=True)
class SprawdzKonkurencje:
    dzien: date
    spolka_osobowa_lub_organ: bool
    udzial: Decimal | None
    powoluje_zarzad: bool
    zgoda: bool
