"""Dane proporcji VAT: rodzaj i cel proporcji, dane reguły, polecenie operacji i wynik zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajProporcji(Enum):
    # Sprzedaż to proporcja z art. 90, działalność to proporcja z wybranej miary (art. 86 ust. 2a).
    SPRZEDAZ = auto()
    DZIALALNOSC = auto()


class CelProporcji(Enum):
    # Wstępna liczy się z danych roku poprzedniego, a za zakończony rok z danych tego roku.
    WSTEPNA = auto()
    ZAKONCZONY_ROK = auto()


@dataclass(frozen=True, slots=True)
class DaneProporcji:
    rodzaj: RodzajProporcji
    cel: CelProporcji
    # Sprzedaż: obrót netto z prawem do odliczenia i całkowity, bez sprzedaży środków trwałych i pomocniczych transakcji.
    # Działalność: wybrana miara, np. obrót, godziny albo powierzchnia.
    licznik: Decimal
    mianownik: Decimal
    # Podatnik uznaje dane roku poprzedniego za niereprezentatywne (art. 90 ust. 9).
    niereprezentatywna: bool
    # Ułamek podany przez podatnika, potrzebny tylko przy proporcji szacunkowej.
    szacunkowa: Decimal | None
    # Uproszczenie z art. 90 ust. 10, przy działalności przez art. 86 ust. 2g.
    uproszczenie: bool
    # Podatek naliczony niepodlegający odliczeniu w skali roku, potrzebny tylko przy uproszczeniu do 100 %.
    nieodliczony_rok: Decimal | None
    # Dzień pierwszego zastosowania proporcji szacunkowej, od którego liczy się termin zawiadomienia.
    pierwsze_zastosowanie: date | None
    # Dzień przesłania ewidencji, przy którym termin zawiadomienia może być wcześniejszy.
    przeslanie_jpk: date | None


@dataclass(frozen=True, slots=True)
class PolecenieProporcji:
    # Polecenie z formularza: rok wskazuje, za który rok liczy się proporcja, a reszta pól to dane proporcji.
    rok: int
    rodzaj: RodzajProporcji
    cel: CelProporcji
    licznik: Decimal
    mianownik: Decimal
    niereprezentatywna: bool
    szacunkowa: Decimal | None
    uproszczenie: bool
    nieodliczony_rok: Decimal | None
    pierwsze_zastosowanie: date | None
    przeslanie_jpk: date | None

    def dane(self) -> DaneProporcji:
        return DaneProporcji(
            self.rodzaj,
            self.cel,
            self.licznik,
            self.mianownik,
            self.niereprezentatywna,
            self.szacunkowa,
            self.uproszczenie,
            self.nieodliczony_rok,
            self.pierwsze_zastosowanie,
            self.przeslanie_jpk,
        )


@dataclass(frozen=True, slots=True)
class WynikZapisuProporcji:
    # Numer zapisanego obliczenia i zdanie dla człowieka.
    id: int
    zdanie: str
