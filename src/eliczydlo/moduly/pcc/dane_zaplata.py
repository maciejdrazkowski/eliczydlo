"""Zapłata i deklaracja PCC: polecenia, stan czynności i wynik zapisu. Same kształty danych, bez reguł i zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin

# Rodzaj oświadczenia, pod którym leży złożenie deklaracji PCC: czynności albo zbiorczej za miesiąc.
RODZAJ_DEKLARACJI = "pcc_deklaracja"


@dataclass(frozen=True, slots=True)
class CzescZaplaty:
    czynnosc_id: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszZaplatePcc:
    data: date
    czesci: tuple[CzescZaplaty, ...]
    # Wymagany tylko wtedy, gdy podatek płacą wspólnicy solidarnie w spółce cywilnej.
    wspolnik_id: str | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class CofnijZaplatePcc:
    wplata_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszDeklaracjePcc:
    # Dokładnie jedno z dwóch pierwszych pól: albo czynność, albo miesiąc zbiorczej deklaracji.
    czynnosc_id: int | None
    miesiac: Okres | None
    dzien_zlozenia: date


@dataclass(frozen=True, slots=True)
class CofnijDeklaracjePcc:
    czynnosc_id: int | None
    miesiac: Okres | None
    powod: str


@dataclass(frozen=True, slots=True)
class StanPcc:
    czynnosc_id: int
    # Pełny podatek czynności, przed odjęciem części objętej ratami.
    podatek: Decimal | None
    zaplacono: Decimal
    # Reszta po ratach i wpłatach; `None` znaczy, że reszty nie da się ustalić.
    zostalo: Decimal | None
    ostatnia_wplata: date | None
    deklaracja: date | None
    termin: Termin | None


@dataclass(frozen=True, slots=True)
class WynikZapisuPcc:
    zdanie: str
