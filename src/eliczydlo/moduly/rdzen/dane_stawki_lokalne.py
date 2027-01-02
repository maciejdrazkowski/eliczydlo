"""Dane stawek, granic i obowiązku podatków lokalnych: wejścia reguł, pozycje z dokumentu i wynik liczenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.rdzen.dane_podatek_lokalny import PodatekLokalny
from eliczydlo.silnik.slad import Obliczenie


class ZdarzenieLokalne(Enum):
    POWSTANIE = "powstanie"
    # Zakończenie budowy albo początek użytkowania przed wykończeniem, bo art. 6 ust. 2 wymienia oba zdarzenia.
    ZAKONCZENIE_BUDOWY = "zakonczenie_budowy"
    ZMIANA = "zmiana"
    USTANIE = "ustanie"


class Sklada(Enum):
    INFORMACJE = "informacje"
    DEKLARACJE = "deklaracje"


class Kategoria(Enum):
    GRUNTY_DZIALALNOSC = "grunty_dzialalnosc"
    GRUNTY_POD_WODAMI = "grunty_pod_wodami"
    GRUNTY_POZOSTALE = "grunty_pozostale"
    GRUNTY_REWITALIZACJA = "grunty_rewitalizacja"
    BUDYNKI_MIESZKALNE = "budynki_mieszkalne"
    BUDYNKI_DZIALALNOSC = "budynki_dzialalnosc"
    BUDYNKI_MATERIAL_SIEWNY = "budynki_material_siewny"
    BUDYNKI_ZDROWIE = "budynki_zdrowie"
    BUDYNKI_POZOSTALE = "budynki_pozostale"
    BUDOWLE_DZIALALNOSC = "budowle_dzialalnosc"
    CIEZAROWY_DO_5_5 = "ciezarowy_do_5_5"
    CIEZAROWY_DO_9 = "ciezarowy_do_9"
    CIEZAROWY_PONIZEJ_12 = "ciezarowy_ponizej_12"
    CIEZAROWY_OD_12 = "ciezarowy_od_12"
    CIAGNIK_PONIZEJ_12 = "ciagnik_ponizej_12"
    CIAGNIK_DO_36 = "ciagnik_do_36"
    CIAGNIK_PONAD_36 = "ciagnik_ponad_36"
    PRZYCZEPA_PONIZEJ_12 = "przyczepa_ponizej_12"
    PRZYCZEPA_DO_36 = "przyczepa_do_36"
    PRZYCZEPA_PONAD_36 = "przyczepa_ponad_36"
    AUTOBUS_PONIZEJ_22 = "autobus_ponizej_22"
    AUTOBUS_OD_22 = "autobus_od_22"


KATEGORIE_NIERUCHOMOSCI: frozenset[Kategoria] = frozenset(
    (
        Kategoria.GRUNTY_DZIALALNOSC,
        Kategoria.GRUNTY_POD_WODAMI,
        Kategoria.GRUNTY_POZOSTALE,
        Kategoria.GRUNTY_REWITALIZACJA,
        Kategoria.BUDYNKI_MIESZKALNE,
        Kategoria.BUDYNKI_DZIALALNOSC,
        Kategoria.BUDYNKI_MATERIAL_SIEWNY,
        Kategoria.BUDYNKI_ZDROWIE,
        Kategoria.BUDYNKI_POZOSTALE,
        Kategoria.BUDOWLE_DZIALALNOSC,
    )
)

KATEGORIE_TRANSPORTU: frozenset[Kategoria] = frozenset(
    (
        Kategoria.CIEZAROWY_DO_5_5,
        Kategoria.CIEZAROWY_DO_9,
        Kategoria.CIEZAROWY_PONIZEJ_12,
        Kategoria.CIEZAROWY_OD_12,
        Kategoria.CIAGNIK_PONIZEJ_12,
        Kategoria.CIAGNIK_DO_36,
        Kategoria.CIAGNIK_PONAD_36,
        Kategoria.PRZYCZEPA_PONIZEJ_12,
        Kategoria.PRZYCZEPA_DO_36,
        Kategoria.PRZYCZEPA_PONAD_36,
        Kategoria.AUTOBUS_PONIZEJ_22,
        Kategoria.AUTOBUS_OD_22,
    )
)


@dataclass(frozen=True, slots=True)
class DaneObowiazku:
    podatek: PodatekLokalny
    zdarzenie: ZdarzenieLokalne
    sklada: Sklada


@dataclass(frozen=True, slots=True)
class DanePrzedmiotu:
    kategoria: Kategoria
    # Metry kwadratowe, hektary dla gruntów pod wodami, wartość w złotych dla budowli albo liczba pojazdów.
    podstawa: Decimal
    # Z uchwały gminy; dla budowli ułamek.
    stawka: Decimal
    miesiace: int
    miesiace_roku: int


@dataclass(frozen=True, slots=True)
class KwotaPrzedmiotu:
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DaneRokuLokalnego:
    # Podatek od nieruchomości ma regułę kwoty 100 zł, a od pojazdów jej nie ma.
    podatek: PodatekLokalny
    przedmioty: tuple[KwotaPrzedmiotu, ...]


@dataclass(frozen=True, slots=True)
class DaneMasy:
    masa: Decimal


@dataclass(frozen=True, slots=True)
class DaneTargowej:
    stawka: Decimal
    dni: int


@dataclass(frozen=True, slots=True)
class Przedmiot:
    nazwa: str
    kategoria: Kategoria
    podstawa: Decimal
    stawka: Decimal
    # `None` znaczy cały rok. Daty są pierwszym i ostatnim dniem miesiąca.
    od: date | None
    do: date | None


@dataclass(frozen=True, slots=True)
class PoliczLokalny:
    podatek: PodatekLokalny
    rok: int
    przedmioty: tuple[Przedmiot, ...]


@dataclass(frozen=True, slots=True)
class SprawdzObowiazek:
    podatek: PodatekLokalny
    zdarzenie: ZdarzenieLokalne
    # Dzień zdarzenia, od którego liczy się obowiązek i terminy.
    dzien: date
    # `None` dobiera program: JDG przy nieruchomościach składa informację, reszta deklarację.
    sklada: Sklada | None


@dataclass(frozen=True, slots=True)
class SprawdzMase:
    rok: int
    masa: Decimal


@dataclass(frozen=True, slots=True)
class PoliczOplateTargowa:
    dzien: date
    stawka: Decimal
    dni: int


@dataclass(frozen=True, slots=True)
class WynikStawkiLokalnej:
    obliczenie: Obliczenie
    # Podatek albo opłata w złotych; `None` dla obowiązku i kategorii, które nie mają kwoty.
    kwota: Decimal | None
    uwagi: tuple[str, ...]
