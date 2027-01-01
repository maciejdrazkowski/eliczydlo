"""Dane podatku rocznego PIT: wejścia reguł skali i podatku liniowego, wspólne dla zaliczki, zeznania i doradcy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DanePodatku:
    # Dochód z działalności od 1 stycznia. Nie jest ujemny, bo o stratach decyduje osobna reguła.
    dochod: Decimal
    # Dochody z innych źródeł na skali, bez strat. Na liniowym muszą wynosić zero, inaczej reguła odmawia.
    inne_dochody: Decimal
    # Suma odliczeń już po limitach, które liczy się przed podatkiem.
    odliczenia: Decimal
