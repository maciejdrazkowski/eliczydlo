"""Dane wyceny likwidacyjnej: składniki majątku, polecenie wyceny i wynik z wierszami."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneWyceny:
    # Jedna pozycja majątku dla reguły. Reguła liczy tylko z tych czterech kwot.
    cena_sprzedazy_netto: Decimal
    cena_nabycia: Decimal
    umorzenie: Decimal
    odpisy_utraty: Decimal


@dataclass(frozen=True, slots=True)
class PozycjaWyceny:
    nazwa: str
    cena_sprzedazy_netto: Decimal
    cena_nabycia: Decimal
    umorzenie: Decimal
    odpisy_utraty: Decimal


@dataclass(frozen=True, slots=True)
class WycenMajatek:
    dzien: date
    pozycje: tuple[PozycjaWyceny, ...]
    rezerwa_na_koszty: Decimal


@dataclass(frozen=True, slots=True)
class WierszWyceny:
    id: int
    nazwa: str
    wartosc_ksiegowa: Decimal
    wycena: Decimal
    roznica: Decimal
    # Wartość zbywcza dotyczy tylko spółki z o.o., bo tylko tam przepis każe ją przyjąć do bilansu.
    wartosc_zbywcza: Decimal | None


@dataclass(frozen=True, slots=True)
class WynikWyceny:
    wiersze: tuple[WierszWyceny, ...]
    uwagi: tuple[str, ...]
    razem_wycena: Decimal
    na_kapital_z_aktualizacji: Decimal
