"""Typy wspólne płac: tytuł ubezpieczeń z umowy i tytuł obcy z pozycji listy płac."""

from __future__ import annotations

from enum import Enum, auto


class Objecie(Enum):
    OBOWIAZKOWE = auto()
    DOBROWOLNE = auto()
    BRAK = auto()


class TytulObcy(Enum):
    # Tytuł obcy to pozycja listy, a nie rodzaj umowy: osoba może mieć etat u innego płatnika obok zlecenia tutaj.
    BRAK = auto()
    ETAT = auto()
    WCZESNIEJSZE_ZLECENIE = auto()
    DZIALALNOSC = auto()
    ZASILEK_MACIERZYNSKI = auto()


class Plec(Enum):
    KOBIETA = auto()
    MEZCZYZNA = auto()


class RodzajPodatku(Enum):
    ZALICZKA = auto()
    RYCZALT_ART_30 = auto()
    RYCZALT_ART_29 = auto()
