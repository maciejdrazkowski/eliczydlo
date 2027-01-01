"""Zobowiązania i sprawy: wspólny kształt pozycji na liście, którą pokazuje każdy moduł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin


class PodatekPrzedawnienia(Enum):
    VAT = "VAT"
    ZALICZKA_PIT = "ZALICZKA_PIT"
    ROCZNY_PIT = "ROCZNY_PIT"
    RYCZALT = "RYCZALT"
    ROCZNY_RYCZALT = "ROCZNY_RYCZALT"
    ZALICZKA_CIT = "ZALICZKA_CIT"
    ROCZNY_CIT = "ROCZNY_CIT"
    CIT_ESTONSKI = "CIT_ESTONSKI"
    PCC = "PCC"
    PODATEK_PLATNIKA = "PODATEK_PLATNIKA"


@dataclass(frozen=True, slots=True)
class Zobowiazanie:
    klucz: str
    nazwa: str
    # Należność przed wpłatami. `None` z `powod_braku_kwoty` znaczy, że kwoty nie dało się policzyć.
    kwota: Decimal | None
    termin: Termin
    encja: str
    # Tekst, bo zobowiązanie może dotyczyć okresu, np. `2027-01`.
    encja_id: str
    # `None` znaczy, że wpłat nie sprawdzono, a nie że nic nie zostało.
    zostalo: Decimal | None = None
    zalatwiono: date | None = None
    powod_braku_kwoty: OpisOdmowy | None = None


@dataclass(frozen=True, slots=True)
class Sprawa:
    klucz: str
    nazwa: str
    opis: str
    operacja: str
    encja_id: str
    pilne: bool


@dataclass(frozen=True, slots=True)
class NadplataZeznania:
    podatek: PodatekPrzedawnienia
    okres: Okres
    wspolnik_id: str | None
    kwota: Decimal
    termin_zwrotu: date | None
