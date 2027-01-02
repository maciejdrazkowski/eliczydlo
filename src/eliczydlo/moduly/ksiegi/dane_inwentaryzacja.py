"""Dane inwentaryzacji: rodzaje składników, powody spisu i odstąpienie od inwentaryzacji (UoR art. 26)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class RodzajSkladnika(Enum):
    GOTOWKA = auto()
    PAPIERY_MATERIALNE = auto()
    ZAPASY = auto()
    ZAPASY_STRZEZONE = auto()
    SRODKI_TRWALE = auto()
    SRODKI_TRWALE_STRZEZONE = auto()
    NIERUCHOMOSC = auto()
    NIERUCHOMOSC_INWESTYCYJNA = auto()
    MASZYNY_W_BUDOWIE = auto()
    RACHUNEK_BANKOWY = auto()
    NALEZNOSC = auto()
    POZYCZKA_UDZIELONA = auto()
    POWIERZONE_KONTRAHENTOM = auto()
    GRUNT_LUB_PRAWO = auto()
    SRODEK_TRUDNO_DOSTEPNY = auto()
    NALEZNOSC_SPORNA = auto()
    ROZRACHUNEK_Z_OSOBA_BEZ_KSIAG = auto()
    PUBLICZNOPRAWNE = auto()
    POZOSTALE = auto()


class PowodInwentaryzacji(Enum):
    KONIEC_ROKU = auto()
    ZAKONCZENIE_DZIALALNOSCI = auto()
    LIKWIDACJA = auto()
    UPADLOSC = auto()


@dataclass(frozen=True, slots=True)
class DaneInwentaryzacji:
    rodzaj: RodzajSkladnika
    powod: PowodInwentaryzacji
    # Przy końcu roku dzień bilansowy, a przy pozostałych powodach dzień zakończenia, likwidacji albo upadłości.
    data_zdarzenia: date
    # Koniec okresu obrotowego plus 12 miesięcy, liczony przez usługę.
    nastepny_dzien_bilansowy: date
    # Dzień, na który ustalono stan przy ostatniej czynnej inwentaryzacji tego rodzaju. Nie jest to data spisu.
    data_poprzedniej: date | None
    metoda_podstawowa_niemozliwa: bool


class Odstapienie(Enum):
    POLACZENIE_LUB_PODZIAL = auto()
    ZAWIESZENIE = auto()


@dataclass(frozen=True, slots=True)
class DaneOdstapienia:
    powod: Odstapienie
    umowa_pisemna: bool
    zawieszona_caly_rok: bool
    odpisy_lub_inne_zdarzenia: bool
