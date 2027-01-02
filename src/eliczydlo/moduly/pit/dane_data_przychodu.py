"""Dane przychodu z art. 14 ust. 1 PIT: rodzaj wpływu i daty, z których reguła ustala dzień powstania przychodu.

Dane biorą się z faktur i zapisów KPiR.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class RodzajPrzychodu(Enum):
    RZECZ_PRAWO_USLUGA = auto()
    OKRES_ROZLICZENIOWY = auto()
    MEDIA = auto()
    INNY_PRZYCHOD = auto()
    WPLATA_NA_POCZET = auto()
    WPLATA_Z_KASY = auto()


@dataclass(frozen=True, slots=True)
class DanePrzychodu:
    rodzaj: RodzajPrzychodu
    # Dzień wydania rzeczy, zbycia prawa albo wykonania usługi, art. 14 ust. 1c. Wymagany przy RZECZ_PRAWO_USLUGA.
    data_wykonania: date | None
    # Dzień wystawienia faktury, art. 14 ust. 1c pkt 1.
    data_faktury: date | None
    # Dzień otrzymania zapłaty, art. 14 ust. 1c pkt 2, ust. 1i oraz wpłaty na poczet i z kasy.
    data_zaplaty: date | None
    # Ostatni dzień okresu rozliczeniowego z umowy albo faktury, art. 14 ust. 1e i 1h.
    koniec_okresu_rozliczeniowego: date | None
    # Ostatni dzień okresu poprzedzającego. Gdy od niego minął ponad rok, okres jest za długi.
    koniec_poprzedniego_okresu: date | None
    # Faktura dokumentuje samą wpłatę na poczet, więc z wcześniejszego okresu nie wchodzi do przychodu.
    faktura_zaliczkowa: bool
    # Podatnik płaci zaliczki kwartalnie, więc okres sprawozdawczy to kwartał, a nie miesiąc.
    okres_kwartalny: bool
    # Wybór na cały rok, czy wpłaty z kasy są przychodem w dniu wpłaty, art. 14 ust. 1j. Tylko przy WPLATA_Z_KASY.
    wybrano_date_wplaty: bool | None
