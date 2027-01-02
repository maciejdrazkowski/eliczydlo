"""Dane korekty zapisów i uproszczeń formy: kwoty pozycji dekretu i brak danych dla wyboru formy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneKorekty:
    """Najmniejsza i największa kwota pozycji dekretu ze znakiem. Liczy je usługa dekretu z N08-1-4."""

    najmniejsza: Decimal
    najwieksza: Decimal


@dataclass(frozen=True, slots=True)
class DaneFormy:
    """Uproszczenia zależą tylko od formy i księgi firmy, więc reguła nie potrzebuje żadnych danych."""
