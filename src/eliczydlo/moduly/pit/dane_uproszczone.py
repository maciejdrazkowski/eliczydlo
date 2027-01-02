"""Dane zaliczek uproszczonych: zeznania złożone w dwóch poprzednich latach i składka zdrowotna w miesiącu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class ZlozoneZeznanie:
    rok_dochodu: int
    zlozono: date
    dochod: Decimal


@dataclass(frozen=True, slots=True)
class DaneUproszczonej:
    miesiac: Okres
    pierwszy_rok_dzialalnosci: int
    zlozone_rok_wczesniej: tuple[ZlozoneZeznanie, ...]
    zlozone_dwa_lata_wczesniej: tuple[ZlozoneZeznanie, ...]
    # Brak wartości na skali: składka zdrowotna obniża zaliczkę tylko przy podatku liniowym.
    zdrowotna_w_miesiacu: Decimal | None
    zdrowotna_wykorzystana: Decimal | None
    bez_zaliczki: bool


@dataclass(frozen=True, slots=True)
class ZapiszPodstaweUproszczonej:
    rok_dochodu: int
    zlozono: date
    korekta: bool
    # Brak kwoty zostawia zapisany dochód bez zmian.
    dochod: Decimal | None
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class PodstawyUproszczonej:
    rok_wczesniej: Decimal | None
    dwa_lata_wczesniej: Decimal | None
