"""Dane ewidencji przebiegu pojazdu w KPiR: przejazdy, stany licznika, pojazdy specjalne i polecenia.

Przejazd i stan licznika to osobne wiersze. Przejazd wskazuje stan licznika przez jego numer, a wyliczenie
kilometrów bierze stany z tych wierszy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class PrzeznaczeniePojazdu(Enum):
    POMOC_DROGOWA = auto()
    POGRZEBOWY = auto()
    BANKOWOZ_A_B = auto()
    INNE = auto()


@dataclass(frozen=True, slots=True)
class Przejazd:
    nr: int
    dzien: date
    cel: str
    skad: str
    dokad: str
    km: int
    osoba: str
    podatnik: bool
    udostepnienie: bool
    licznik_wydania: int | None
    licznik_zwrotu: int | None
    # Początek okna ewidencji, w którym wpis powstał. Numery liczą się osobno w każdym oknie, więc reguła
    # musi wiedzieć, do którego okna należy wpis. None znaczy jedno okno bez podziału.
    okno_od: date | None = None


@dataclass(frozen=True, slots=True)
class DanePrzebiegu:
    # Tylko czynne przejazdy z okresu. Stany licznika to początek okresu i koniec okresu.
    nr_rejestracyjny: str | None
    okres: Okres
    licznik_poczatek: int | None
    licznik_koniec: int | None
    przejazdy: tuple[Przejazd, ...]
    potwierdzono: date | None


@dataclass(frozen=True, slots=True)
class PojazdSpecjalny:
    przeznaczenie: PrzeznaczeniePojazdu
    dokument_pojazdu_specjalnego: bool
    warunki_odrebne: bool
    przedmiot_dzialalnosci: bool


@dataclass(frozen=True, slots=True)
class DaneKilometrowki:
    miesiac: Okres
    ewidencja_jest: bool
    pola_ust_7: bool
    potwierdzono: date | None


@dataclass(frozen=True, slots=True)
class RozpocznijEwidencje:
    pojazd_id: int
    od: date
    stan_km: int


@dataclass(frozen=True, slots=True)
class ZakonczEwidencje:
    pojazd_id: int
    dzien: date
    stan_km: int


@dataclass(frozen=True, slots=True)
class ZapiszLicznik:
    pojazd_id: int
    dzien: date
    stan_km: int


@dataclass(frozen=True, slots=True)
class DodajPrzejazd:
    pojazd_id: int
    dzien: date
    cel: str
    skad: str
    dokad: str
    km: int
    osoba: str
    podatnik: bool
    udostepnienie: bool
    licznik_wydania: int | None
    licznik_zwrotu: int | None


@dataclass(frozen=True, slots=True)
class CofnijPrzejazd:
    przejazd_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PotwierdzOkres:
    pojazd_id: int
    okres: Okres
    dzien: date


@dataclass(frozen=True, slots=True)
class PokazPrzebieg:
    pojazd_id: int
    okres: Okres


@dataclass(frozen=True, slots=True)
class WynikPrzebiegu:
    wiersze: tuple[Przejazd, ...]
    obliczenie: Obliczenie
