"""Liczenie terminów ze wzorów: dzień miesiąca, dzień roku, odstępy i przesunięcie na dzień roboczy.

Wzór wskazuje dzień od zdarzenia. Przesunięcie działa dopiero na jego wyniku, więc
dzień ustawowy z przepisu zostaje widoczny obok dnia po przesunięciu.
"""

from calendar import monthrange
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum
from typing import assert_never

from eliczydlo.przepisy.kalendarz import czy_roboczy, dni_wolne, nastepny_roboczy, poprzedni_roboczy


@dataclass(frozen=True, slots=True)
class DzienMiesiaca:
    """Dzień miesiąca liczonego od miesiąca zdarzenia. `dzien` równe `None` to ostatni dzień miesiąca."""

    miesiecy_po: int
    dzien: int | None


@dataclass(frozen=True, slots=True)
class DataRoku:
    """Data w roku liczonym od roku zdarzenia. `dzien` równe `None` to ostatni dzień miesiąca."""

    lat_po: int
    miesiac: int
    dzien: int | None


class JednostkaOdstepu(Enum):
    DNI = "dni"
    DNI_ROBOCZE = "dni_robocze"
    DNI_POWSZEDNIE = "dni_powszednie"
    TYGODNIE = "tygodnie"
    MIESIACE = "miesiace"
    LATA = "lata"


@dataclass(frozen=True, slots=True)
class Odstep:
    """Liczba jednostek od zdarzenia, bez dnia zdarzenia. `wstecz` liczy w tył."""

    jednostka: JednostkaOdstepu
    liczba: int
    wstecz: bool


@dataclass(frozen=True, slots=True)
class TegoDnia:
    """Sam dzień zdarzenia. Przesunięcie działa na nim jak na każdym innym wyniku."""


Wzor = DzienMiesiaca | DataRoku | Odstep | TegoDnia


class Przesuniecie(Enum):
    NASTEPNY_ROBOCZY = "NASTEPNY_ROBOCZY"
    POPRZEDNI_ROBOCZY = "POPRZEDNI_ROBOCZY"
    BRAK = "BRAK"


def _miesiac_plus(dzien: date, miesiecy: int) -> date:
    # Termin w miesiącach liczony od dnia zdarzenia: gdy w miesiącu wyniku nie ma tego dnia, wynik to ostatni dzień
    # miesiąca (art. 12 § 3 Ordynacji). Przy latach (§ 4) jest to dzień poprzedzający, czyli dla 29 lutego 28 lutego,
    # a to ten sam wynik co przycięcie.
    rok, indeks = divmod(dzien.year * 12 + dzien.month - 1 + miesiecy, 12)
    miesiac = indeks + 1
    return date(rok, miesiac, min(dzien.day, monthrange(rok, miesiac)[1]))


def _dzien_w_miesiacu(rok: int, miesiac: int, dzien: int | None) -> date:
    # Dzień stały we wzorze nie jest przycinany. Wzór odrzuca przy wczytaniu dzień, którego nie ma w każdym miesiącu,
    # więc dzień spoza miesiąca nie zdarzy się w danych. Ostatni dzień miesiąca to zapis `ostatni`.
    if dzien is None:
        return date(rok, miesiac, monthrange(rok, miesiac)[1])
    return date(rok, miesiac, dzien)


def _czy_powszedni(dzien: date) -> bool:
    # Dzień powszedni to poniedziałek do soboty poza świętem, więc sobota się liczy.
    return dzien.weekday() < 6 and dzien not in dni_wolne(dzien.year)


def _odlicz(zdarzenie: date, liczba: int, kierunek: int, liczony: Callable[[date], bool]) -> date:
    dzien = zdarzenie
    pozostalo = liczba
    while pozostalo:
        dzien += timedelta(days=kierunek)
        if liczony(dzien):
            pozostalo -= 1
    return dzien


def _odstep(odstep: Odstep, zdarzenie: date) -> date:
    kierunek = -1 if odstep.wstecz else 1
    liczba = odstep.liczba
    match odstep.jednostka:
        case JednostkaOdstepu.DNI:
            return zdarzenie + timedelta(days=kierunek * liczba)
        case JednostkaOdstepu.TYGODNIE:
            return zdarzenie + timedelta(weeks=kierunek * liczba)
        case JednostkaOdstepu.MIESIACE:
            return _miesiac_plus(zdarzenie, kierunek * liczba)
        case JednostkaOdstepu.LATA:
            return _miesiac_plus(zdarzenie, kierunek * liczba * 12)
        case JednostkaOdstepu.DNI_ROBOCZE:
            return _odlicz(zdarzenie, liczba, kierunek, czy_roboczy)
        case JednostkaOdstepu.DNI_POWSZEDNIE:
            return _odlicz(zdarzenie, liczba, kierunek, _czy_powszedni)
        case _:
            assert_never(odstep.jednostka)


def policz(wzor: Wzor, zdarzenie: date) -> date:
    """Dzień ustawowy wzoru, przed przesunięciem na dzień roboczy."""
    match wzor:
        case DzienMiesiaca(miesiecy_po=miesiecy_po, dzien=dzien):
            pierwszy = _miesiac_plus(zdarzenie.replace(day=1), miesiecy_po)
            return _dzien_w_miesiacu(pierwszy.year, pierwszy.month, dzien)
        case DataRoku(lat_po=lat_po, miesiac=miesiac, dzien=dzien):
            return _dzien_w_miesiacu(zdarzenie.year + lat_po, miesiac, dzien)
        case Odstep():
            return _odstep(wzor, zdarzenie)
        case TegoDnia():
            return zdarzenie
        case _:
            assert_never(wzor)


def przesun(dzien: date, sposob: Przesuniecie) -> date:
    match sposob:
        case Przesuniecie.NASTEPNY_ROBOCZY:
            return nastepny_roboczy(dzien)
        case Przesuniecie.POPRZEDNI_ROBOCZY:
            return poprzedni_roboczy(dzien)
        case Przesuniecie.BRAK:
            return dzien
        case _:
            assert_never(sposob)


_ODSTEPY: dict[str, tuple[JednostkaOdstepu, bool]] = {
    "po_dniach": (JednostkaOdstepu.DNI, False),
    "po_dniach_roboczych": (JednostkaOdstepu.DNI_ROBOCZE, False),
    "po_dniach_powszednich": (JednostkaOdstepu.DNI_POWSZEDNIE, False),
    "po_tygodniach": (JednostkaOdstepu.TYGODNIE, False),
    "po_miesiacach": (JednostkaOdstepu.MIESIACE, False),
    "po_latach": (JednostkaOdstepu.LATA, False),
    "przed_dniach": (JednostkaOdstepu.DNI, True),
    "przed_dniach_roboczych": (JednostkaOdstepu.DNI_ROBOCZE, True),
    "przed_tygodniach": (JednostkaOdstepu.TYGODNIE, True),
    "przed_miesiacach": (JednostkaOdstepu.MIESIACE, True),
}


def _liczba(dane: Mapping[str, object], pole: str, najmniej: int | None) -> int:
    wartosc = dane.get(pole)
    # bool jest podklasą int w Pythonie, a w TOML `true` nie jest liczbą wzoru
    if not isinstance(wartosc, int) or isinstance(wartosc, bool):
        raise ValueError(f"pole {pole} wzoru musi być liczbą całkowitą, jest {wartosc!r}")
    if najmniej is not None and wartosc < najmniej:
        raise ValueError(f"pole {pole} wzoru musi być co najmniej {najmniej}, jest {wartosc}")
    return wartosc


# Najmniej dni w każdym roku dla danego miesiąca. Dzień stałej daty musi w nim istnieć, żeby data miała jeden dzień.
_NAJMNIEJ_DNI = {1: 31, 2: 28, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}


def _dzien_miesiaca_pola(dane: Mapping[str, object], najwiecej: int) -> int | None:
    wartosc = dane.get("dzien")
    if wartosc == "ostatni":
        return None
    if not isinstance(wartosc, int) or isinstance(wartosc, bool) or not 1 <= wartosc <= najwiecej:
        raise ValueError(f"pole dzien wzoru musi być liczbą od 1 do {najwiecej} albo \"ostatni\", jest {wartosc!r}")
    return wartosc


def wzor_z_danych(dane: Mapping[str, object]) -> Wzor:
    """Wzór z tabeli TOML `wzor = { typ = ... }`. Nieznany typ to błąd danych."""
    typ = dane.get("typ")
    if typ == "dzien_miesiaca":
        return DzienMiesiaca(
            miesiecy_po=_liczba(dane, "miesiecy_po", None),
            dzien=_dzien_miesiaca_pola(dane, min(_NAJMNIEJ_DNI.values())),
        )
    if typ == "data_roku":
        miesiac = _liczba(dane, "miesiac", 1)
        if miesiac > 12:
            raise ValueError(f"pole miesiac wzoru musi być od 1 do 12, jest {miesiac}")
        return DataRoku(
            lat_po=_liczba(dane, "lat_po", None),
            miesiac=miesiac,
            dzien=_dzien_miesiaca_pola(dane, _NAJMNIEJ_DNI[miesiac]),
        )
    if typ == "tego_dnia":
        return TegoDnia()
    if isinstance(typ, str) and typ in _ODSTEPY:
        jednostka, wstecz = _ODSTEPY[typ]
        return Odstep(jednostka=jednostka, liczba=_liczba(dane, "liczba", 1), wstecz=wstecz)
    raise ValueError(f"nieznany typ wzoru terminu: {typ!r}")


def przesuniecie_z_tekstu(tekst: str) -> Przesuniecie:
    for sposob in Przesuniecie:
        if sposob.value == tekst:
            return sposob
    raise ValueError(f"nieznane przesunięcie terminu: {tekst!r}")
