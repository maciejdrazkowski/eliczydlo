"""Dane inwentaryzacji: rodzaje składników, powody spisu i odstąpienie od inwentaryzacji (UoR art. 26)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ksiegi.dane_dekret import Strona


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


# Spis i rozliczenie różnic (krok N08-2-3). Kwoty w złotych w `Decimal`, daty jako `date`.


@dataclass(frozen=True, slots=True)
class DaneRoznicy:
    data_spisu: date
    # Dzień ustalenia stanu, czyli dzień inwentaryzacji z reguły kroku N08-2-2.
    dzien: date
    stan_stwierdzony: Decimal
    # Rzeczywiste przychody i rozchody między spisem a dniem ustalenia, obie liczby nieujemne.
    zwiekszenia: Decimal
    zmniejszenia: Decimal
    # Saldo konta po stronie pozycji na dzień ustalenia.
    stan_ksiegowy: Decimal


@dataclass(frozen=True, slots=True)
class PozycjaInwentaryzacji:
    rodzaj: RodzajSkladnika
    opis: str
    konto: str
    strona: Strona
    data_spisu: date
    stan_stwierdzony: Decimal
    zwiekszenia: Decimal
    zmniejszenia: Decimal
    wylaczone_z_okna: bool
    wyjasnienie: str | None = None


@dataclass(frozen=True, slots=True)
class ZapiszInwentaryzacje:
    okres_obrotowy_id: int
    powod: PowodInwentaryzacji
    osoba: str
    metoda_podstawowa_niemozliwa: bool
    pozycje: tuple[PozycjaInwentaryzacji, ...]
    # None przy końcu roku oznacza koniec okresu obrotowego. Na końcu, bo ma wartość domyślną (decyzja 2.01).
    data_zdarzenia: date | None = None


@dataclass(frozen=True, slots=True)
class WynikInwentaryzacji:
    id: int
    liczba_pozycji: int
    liczba_roznic: int


@dataclass(frozen=True, slots=True)
class RozliczRoznice:
    pozycja_id: int
    konto_rozliczenia: str
    wyjasnienie: str


@dataclass(frozen=True, slots=True)
class WynikRozliczenia:
    pozycja_id: int
    dekret_id: int
    roznica: Decimal


@dataclass(frozen=True, slots=True)
class StornujInwentaryzacje:
    inwentaryzacja_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PlanInwentaryzacji:
    okres_obrotowy_id: int


@dataclass(frozen=True, slots=True)
class WierszPlanu:
    rodzaj: RodzajSkladnika
    metoda: str
    wymagana: bool
    rozpocznij_od: date
    zakoncz_do: date
    poprzednia: date | None


# Wynik planu niesie wiersze pod kluczem `wiersze`, tak jak lista kont, żeby tabela mogła je odczytać.
@dataclass(frozen=True, slots=True)
class ListaPlanu:
    wiersze: tuple[WierszPlanu, ...]
