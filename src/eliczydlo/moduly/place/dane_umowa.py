"""Rodzaje umów i rodzaje tytułu płacowego: typy wspólne dla kroków płac, które czytają umowę."""

from __future__ import annotations

from enum import Enum, auto


class RodzajUmowy(Enum):
    UMOWA_O_PRACE = auto()
    UMOWA_ZLECENIA = auto()
    POWOLANIE = auto()
    UMOWA_O_DZIELO = auto()


class Kup(Enum):
    PODSTAWOWE = auto()
    PODWYZSZONE = auto()
    PROCENT20 = auto()
    TWORCA = auto()
    BRAK = auto()


class InnyTytul(Enum):
    STUDENT_DO_26 = auto()
    ZBIEG_Z_ETATEM = auto()


class ZwolnienieFp(Enum):
    POWROT_Z_URLOPU = auto()
    BEZROBOTNY_50 = auto()
    BEZROBOTNY_DO_30 = auto()
