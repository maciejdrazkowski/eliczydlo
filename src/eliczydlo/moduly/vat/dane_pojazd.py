"""Dane pojazdu VAT: podstawy pełnego odliczenia, zmiana przeznaczenia, polecenia i wyniki. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.vat.dane_wpis import PrawoOdliczenia
from eliczydlo.silnik.odmowa import Podstawa
from eliczydlo.silnik.okres import Okres

# Dowód korekty zmiany przeznaczenia zaczyna się tym prefiksem. Po nim wycofanie wpisu odróżnia korektę od zwykłego wpisu.
PREFIKS_DOWODU_ZMIANY = "KOR-ZMIANA"


class PodstawaPelnego(Enum):
    # Podstawa, z której wynika pełne odliczenie albo jego brak. BRAK oznacza 50 % bez ewidencji.
    BRAK = auto()
    EWIDENCJA = auto()
    KONSTRUKCJA = auto()
    DZIESIEC_OSOB = auto()
    ODPRZEDAZ_NAJEM = auto()


class Zmiana(Enum):
    # Zmiana przeznaczenia pojazdu: powrót do mieszanego użytku albo zwiększenie odliczenia, sprzedaż liczy się jak zwiększenie.
    NA_MIESZANE = auto()
    NA_FIRMOWE = auto()
    SPRZEDAZ = auto()


@dataclass(frozen=True, slots=True)
class DanePojazdu:
    podstawa: PodstawaPelnego
    dzien: date
    # Ewidencja przebiegu, którą podaje wołający z okna ewidencji. Bez niej EWIDENCJA nie daje pełnego odliczenia.
    ewidencja_od: date | None
    ewidencja_do: date | None
    pierwszy_wydatek: date | None
    # Dzień pierwszej przyjętej wysyłki JPK za miesiąc pierwszego wydatku. None: jeszcze nie przesłano.
    przeslanie_jpk: date | None
    # Dzień złożenia VAT-26. None: brak złożenia.
    zlozenie_vat26: date | None
    # Prawo z ostatniej czynnej zmiany przeznaczenia na dzień, None: bez zmiany. Zmiana ustala udział ponad podstawę.
    prawo_po_zmianie: PrawoOdliczenia | None


@dataclass(frozen=True, slots=True)
class DaneKorektyPojazdu:
    zmiana: Zmiana
    podatek: Decimal
    wartosc_poczatkowa: Decimal
    miesiac_nabycia: Okres
    miesiac_zmiany: Okres
    udzial_przed: Decimal
    # Proporcja z art. 90 użyta przy odliczeniu, 1 gdy pełna.
    proporcja: Decimal


@dataclass(frozen=True, slots=True)
class PytanieOPojazd:
    pojazd_id: int
    dzien: date
    ewidencja_od: date | None
    ewidencja_do: date | None


@dataclass(frozen=True, slots=True)
class StatusPojazdu:
    ewidencja_wymagana: bool
    podstawa_braku_ewidencji: Podstawa | None
    prawo_do_pelnego: bool


@dataclass(frozen=True, slots=True)
class Pojazd:
    id: int
    nr_rejestracyjny: str | None
    nazwa: str
    prywatny: bool


@dataclass(frozen=True, slots=True)
class PojazdNaDzien:
    id: int
    nr_rejestracyjny: str | None
    nazwa: str
    prywatny: bool
    podstawa: PodstawaPelnego
    udzial: Decimal
    # Udział z ewidencją tylko wtedy, gdy ewidencja przebiegu istnieje; okna ewidencji zna kpir.
    pod_warunkiem_ewidencji: bool


@dataclass(frozen=True, slots=True)
class ListaPojazdow:
    # Wynik listy operacji: strona czyta pole `wiersze`, a kolumny nazywają pola wiersza.
    wiersze: tuple[PojazdNaDzien, ...]


@dataclass(frozen=True, slots=True)
class ZapiszPojazd:
    nr_rejestracyjny: str
    nazwa: str
    prywatny: bool
    podstawa: PodstawaPelnego
    pierwszy_wydatek: date | None


@dataclass(frozen=True, slots=True)
class ZapiszVat26:
    pojazd_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class WycofajPojazd:
    pojazd_id: int


@dataclass(frozen=True, slots=True)
class WycofajZmiane:
    zmiana_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZmienPrzeznaczenie:
    pojazd_id: int
    zmiana: Zmiana
    dzien: date
    wartosc_poczatkowa: Decimal


@dataclass(frozen=True, slots=True)
class PolecenieDnia:
    dzien: date


@dataclass(frozen=True, slots=True)
class PolecenieKorekty:
    # Polecenie z formularza: miesiąc nabycia i miesiąc zmiany jako dzień pierwszy miesiąca, reszta to dane korekty.
    zmiana: Zmiana
    podatek: Decimal
    wartosc_poczatkowa: Decimal
    miesiac_nabycia: date
    miesiac_zmiany: date
    udzial_przed: Decimal
    proporcja: Decimal

    def dane(self) -> DaneKorektyPojazdu:
        return DaneKorektyPojazdu(
            self.zmiana,
            self.podatek,
            self.wartosc_poczatkowa,
            Okres.miesiac(self.miesiac_nabycia.year, self.miesiac_nabycia.month),
            Okres.miesiac(self.miesiac_zmiany.year, self.miesiac_zmiany.month),
            self.udzial_przed,
            self.proporcja,
        )


@dataclass(frozen=True, slots=True)
class WynikZapisuPojazdu:
    # Numer zapisanego wiersza i zdanie dla człowieka.
    id: int
    zdanie: str
