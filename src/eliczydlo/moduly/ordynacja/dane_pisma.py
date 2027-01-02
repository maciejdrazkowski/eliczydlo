"""Dane pism organu: doręczenia, terminy odpowiedzi, zgoda w e-Urzędzie Skarbowym i polecenia operacji. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class Nadawca(Enum):
    KAS = auto()
    ZUS = auto()
    INNY_ORGAN = auto()


class SposobElektroniczny(Enum):
    E_DORECZENIE = auto()
    E_US = auto()


class SposobPapierowy(Enum):
    DO_RAK = auto()
    AWIZO = auto()
    ODMOWA_PRZYJECIA = auto()


class StanZgody(Enum):
    # Zgoda na doręczanie na konto w e-US: brak tego dnia, od tego dnia albo już wcześniej.
    BRAK = auto()
    OD_TEGO_DNIA = auto()
    WCZESNIEJ = auto()


class JednostkaTerminu(Enum):
    DNI = auto()
    MIESIACE = auto()


class SposobPisma(Enum):
    DO_RAK = auto()
    AWIZO = auto()
    ODMOWA_PRZYJECIA = auto()
    E_DORECZENIE = auto()
    E_US = auto()


class SposobOdpowiedzi(Enum):
    E_US = auto()
    E_DORECZENIA = auto()
    POCZTA_POLSKA = auto()
    POCZTA_UE = auto()
    POCZTA_POZA_UE = auto()
    KONSULAT = auto()
    URZAD = auto()
    KURIER = auto()


@dataclass(frozen=True, slots=True)
class DaneDoreczeniaElektronicznego:
    sposob: SposobElektroniczny
    nadawca: Nadawca
    # Dzień wpłynięcia pisma na konto albo do systemu, od którego liczy się termin.
    wplynelo: date
    # None znaczy, że nie odebrano albo użytkownik jeszcze nie podał dnia.
    odebrano: date | None
    zgoda: StanZgody
    obowiazek_konta: bool
    automatyczne: bool


@dataclass(frozen=True, slots=True)
class DaneDoreczeniaPapierowego:
    sposob: SposobPapierowy
    # Dzień wręczenia, pierwszego awiza albo odmowy.
    zdarzenie: date
    odebrano: date | None


@dataclass(frozen=True, slots=True)
class DaneTerminuOdpowiedzi:
    doreczono: date
    jednostka: JednostkaTerminu
    liczba: int


@dataclass(frozen=True, slots=True)
class DaneZlozeniaEus:
    zarejestrowano: date
    # Ostatni dzień terminu odpowiedzi.
    termin: date
    zgoda: StanZgody
    obowiazek_konta: bool


@dataclass(frozen=True, slots=True)
class StanPisma:
    id: int
    nadawca: Nadawca
    organ: str
    znak: str
    # None znaczy, że pismo czeka na odbiór.
    doreczono: date | None
    zalozone: bool
    doreczenie_najpozniej: date | None
    odpowiedz_do: date | None
    odpowiedziano: date | None
    # None znaczy, że nie ma odpowiedzi, terminu albo daty potrzebnej do oceny.
    w_terminie: bool | None
    # Dzień załatwienia bez odpowiedzi.
    zalatwiono: date | None
    uwaga: str
    sposob: SposobPisma
    data_odebrania: date | None


@dataclass(frozen=True, slots=True)
class PokazPisma:
    """Lista nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class ListaPisma:
    wiersze: tuple[StanPisma, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapiszPismo:
    nadawca: Nadawca
    organ: str
    znak: str
    sposob: SposobPisma
    data_zdarzenia: date
    data_odebrania: date | None
    automatyczne: bool
    obowiazek_konta: bool
    termin_jednostka: JednostkaTerminu | None
    termin_liczba: int | None


@dataclass(frozen=True, slots=True)
class PodgladPisma:
    doreczono: date | None
    zalozone: bool
    doreczenie_najpozniej: date | None
    odpowiedz_do: date | None
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapiszOdpowiedz:
    pismo_id: int
    sposob: SposobOdpowiedzi
    znak: str
    data_zdarzenia: date
    dotarlo: date | None
    dowod_otrzymania: date | None


@dataclass(frozen=True, slots=True)
class DowodOdpowiedzi:
    pismo_id: int
    dowod_otrzymania: date | None
    dotarlo: date | None


@dataclass(frozen=True, slots=True)
class OdbierzPismo:
    pismo_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class ZalatwPismo:
    pismo_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WycofajPismo:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszZgode:
    od: date


@dataclass(frozen=True, slots=True)
class WycofajZgode:
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapisanaZgoda:
    dzien: date
