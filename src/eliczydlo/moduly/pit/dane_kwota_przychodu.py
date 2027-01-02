"""Dane kwoty przychodu ze sprzedaży PIT: należność z VAT, zmniejszenia, VAT należny i podatek innego państwa."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneKwotyPrzychodu:
    # Należność z VAT, w złotych, z dokumentu sprzedaży. Kwota jest brutto, więc zawiera VAT należny.
    naleznosc: Decimal
    # Wartość zwróconych towarów. Odejmuje się ją od należności, bo zwrot nie jest przychodem.
    zwroty: Decimal
    # Udzielone bonifikaty. Obniżają przychód, bo kupujący zapłacił mniej.
    bonifikaty: Decimal
    # Udzielone skonta. Obniżają przychód z tego samego powodu co bonifikaty.
    skonta: Decimal
    # Polski podatek od towarów i usług należny po zmniejszeniach. Tylko on pomniejsza przychód.
    vat_nalezny: Decimal
    # Podatek od wartości dodanej innego państwa, np. z pozycji OSS. Zawiera się w należności po zmniejszeniach,
    # a gdy go nie ma, wynosi zero.
    podatek_innego_panstwa: Decimal
