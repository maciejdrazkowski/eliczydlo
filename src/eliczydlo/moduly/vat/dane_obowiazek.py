"""Dane dnia obowiązku przy najmie, mediach i obsłudze stałej (art. 19a ust. 5 i 7 ustawy o VAT)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class RodzajMediaNajem(Enum):
    ENERGIA_GAZ = auto()
    TELEKOMUNIKACJA = auto()
    KOMUNALNE_ZAL_3 = auto()
    NAJEM_LEASING = auto()
    OCHRONA = auto()
    OBSLUGA_PRAWNA_BIUROWA = auto()
    DYSTRYBUCJA = auto()


@dataclass(frozen=True, slots=True)
class DaneMediaNajem:
    # Brak rodzaju znaczy, że faktura niesie tylko znacznik usługi z art. 19a ust. 5 pkt 4. Reguła rodzaju nie czyta.
    rodzaj: RodzajMediaNajem | None
    wykonanie: date
    faktura: date | None
    termin_platnosci: date | None
    import_uslug: bool
    procedura_szczegolna: bool
