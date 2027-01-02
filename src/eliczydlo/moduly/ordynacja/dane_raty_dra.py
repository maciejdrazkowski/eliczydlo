"""Podział wpłaty raty ZUS_DRA na składki: rodzaje, pozycje podziału i odczyt składek z rat. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING

from eliczydlo.silnik.okres import Okres

if TYPE_CHECKING:
    # Import tylko dla adnotacji: `dane_raty` importuje ten plik w czasie działania, więc cykl byłby błędem.
    from eliczydlo.moduly.ordynacja.dane_raty import WplataRaty


class CzescDra(Enum):
    SPOLECZNE = "spoleczne"
    ZDROWOTNA = "zdrowotna"
    FP_FS = "fp-fs"
    PLATNIKA = "platnika"


@dataclass(frozen=True, slots=True)
class CzescWplatyDra:
    rodzaj: CzescDra
    kwota: Decimal
    # `None`: płatnik z decyzji. Liczba: osoba współpracująca.
    osoba_id: int | None = None


@dataclass(frozen=True, slots=True)
class SkladkaZRaty:
    wplata_id: int
    data: date
    # Miesiąc należności z decyzji, RRRR-MM.
    okres_naleznosci: Okres
    rodzaj: CzescDra
    kwota: Decimal
    osoba_id: int | None


@dataclass(frozen=True, slots=True)
class SkladkiZRat:
    skladki: tuple[SkladkaZRaty, ...]
    # Wpłaty bez wierszy podziału, których część należności jest większa od zera albo nieznana.
    bez_podzialu: tuple[WplataRaty, ...]
