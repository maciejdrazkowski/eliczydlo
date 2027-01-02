"""Dane walut: rodzaje operacji i stron bilansu, kursy operacji i wyceny, rachunki, polecenia i wyniki (krok N08-2-4).

Kwoty są w `Decimal`, daty w `date`. Kurs to złote za jednostkę waluty.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajOperacjiWalutowej(Enum):
    KUPNO_SPRZEDAZ_WALUT = auto()
    ZAPLATA = auto()
    POZOSTALA = auto()


class StronaBilansu(Enum):
    # Rozrachunek WN i rachunek walutowy leżą po stronie aktywów, rozrachunek MA po stronie pasywów.
    AKTYWO = auto()
    PASYWO = auto()


@dataclass(frozen=True, slots=True)
class DaneKursuOperacji:
    rodzaj: RodzajOperacjiWalutowej
    dzien_operacji: date
    kwota_waluty: Decimal
    # Kurs z potwierdzenia banku. `None` znaczy, że go nie było.
    kurs_zastosowany: Decimal | None
    # Średni kurs NBP z dnia poprzedzającego operację. `None` przy kursie zastosowanym.
    kurs_sredni: Decimal | None
    data_kursu: date | None


@dataclass(frozen=True, slots=True)
class DaneWyceny:
    strona: StronaBilansu
    kwota_waluty: Decimal
    kurs_sredni: Decimal
    data_kursu: date
    wartosc_ksiegowa: Decimal


@dataclass(frozen=True, slots=True)
class PytanieKursuOperacji:
    """Polecenie odczytu kursu operacji. Kurs NBP dokłada usługa, gdy kurs zastosowany nie wystarcza."""

    waluta: str
    rodzaj: RodzajOperacjiWalutowej
    dzien_operacji: date
    kwota_waluty: Decimal
    kurs_zastosowany: Decimal | None


@dataclass(frozen=True, slots=True)
class SaldoRachunku:
    """Saldo rachunku walutowego z wyciągu na dzień bilansowy, w walucie rachunku."""

    konto: str
    waluta: str
    kwota_waluty: Decimal


@dataclass(frozen=True, slots=True)
class WycenWaluty:
    okres_obrotowy_id: int
    konto_przychodow: str
    konto_kosztow: str
    rachunki: tuple[SaldoRachunku, ...]


@dataclass(frozen=True, slots=True)
class CofnijWycene:
    wycena_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikWycenyWalut:
    wycenione: int
    bez_roznicy: int
    przychody: Decimal
    koszty: Decimal


@dataclass(frozen=True, slots=True)
class WycenaWWyniku:
    """Obroty wyceny walut na kontach wynikowych w roku: wycena z dnia bilansowego i jej odwrócenie."""

    wycena_przychody: Decimal
    wycena_koszty: Decimal
    odwrocenie_przychody: Decimal
    odwrocenie_koszty: Decimal
