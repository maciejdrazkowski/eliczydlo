"""Rodzaje decyzji w sprawie karty doradcy. Zapis robią usługi, a tabele pilnuje migracja 0025."""

from __future__ import annotations

from enum import StrEnum, auto


class RodzajDecyzji(StrEnum):
    # Nazwy wartości muszą być takie jak w CHECK kolumny `rodzaj` z migracji 0025.
    WYBRANE = auto()
    ODLOZONE = auto()
    NIE_DOTYCZY = auto()
    ZAKONCZONE = auto()
    PRZYWROCONE = auto()
