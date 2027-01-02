"""Dane korekty dokumentów ZUS właściciela: przyczyna, dzień zdarzenia i różnica podstawy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class PrzyczynaKorekty(Enum):
    WLASNA = auto()
    ZAWIADOMIENIE = auto()
    DECYZJA = auto()
    KONTROLA = auto()


@dataclass(frozen=True, slots=True)
class DaneKorekty:
    przyczyna: PrzyczynaKorekty
    # Stwierdzenie w firmie, otrzymanie zawiadomienia, uprawomocnienie decyzji albo protokół kontroli.
    dzien: date
    # Różnica podawana ze znakiem. Usługa zdejmuje znak, bo o korekcie decyduje wielkość różnicy.
    # None znaczy, że podstawa się nie zmieniła.
    roznica_podstawy: Decimal | None
    podstawa_deklarowana: bool
    obnizenie_deklarowanej: bool
    tylko_deklaracja: bool
