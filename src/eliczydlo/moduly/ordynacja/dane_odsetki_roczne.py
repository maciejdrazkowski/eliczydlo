"""Odcinki długu i wpłaty dłużnika. Wspólne dla odsetek ustawowych, stałych i handlowych."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class OdcinekDlugu:
    """Dług główny niezapłacony w tych dniach. Odsetki liczy się od kwoty w każdym dniu odcinka."""

    okres: Okres
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WplataDluznika:
    """Wpłata na dług. Wpłata z dnia zapłaty należy jeszcze do odcinka sprzed niej."""

    dzien: date
    kwota: Decimal
