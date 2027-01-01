"""Typy ryczałtu: punkt art. 12 ust. 1 i źródło przychodu.

Wartości są zapisane wprost, bo trafiają do kluczy danych i do śladu obliczenia.
"""

from __future__ import annotations

from enum import Enum


class Punkt(Enum):
    P1 = "1"
    # Litera b dotyczy podmiotu powiązanego i obowiązuje od 1 stycznia 2027 r.
    P1B = "1b"
    P2 = "2"
    P2A = "2a"
    P2B = "2b"
    P3 = "3"
    P4 = "4"
    P5 = "5"
    P6 = "6"
    P7 = "7"
    P8 = "8"
    ZBYCIE_PRAW = "zbycie_praw"


class ZrodloPrzychodu(Enum):
    DZIALALNOSC = "dzialalnosc"
    # Najem prywatny ma własne stawki i limit, więc nie łączy się z działalnością.
    NAJEM_PRYWATNY = "najem_prywatny"
