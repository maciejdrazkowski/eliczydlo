"""Dane do składki zdrowotnej właściciela: zwolnienia z art. 82 ust. 8 do 9b, składka kwotowa z art. 81 ust. 2ya i 2za oraz składka ryczałtu z art. 81 ust. 2e do 2h."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class StopienNiepelnosprawnosci(Enum):
    BRAK = auto()
    LEKKI = auto()
    UMIARKOWANY = auto()
    ZNACZNY = auto()


@dataclass(frozen=True, slots=True)
class DaneZwolnienia:
    miesiac: Okres
    # Emerytura albo renta za miesiąc. Brak pobierania to `None`, bo wtedy warunek art. 82 ust. 8 nie dotyczy osoby.
    swiadczenie: Decimal | None
    # Stopień obowiązuje przez cały miesiąc, więc jeden wpis wystarcza.
    stopien: StopienNiepelnosprawnosci
    # Zasiłek macierzyński miesięcznie. `None` znaczy, że zasiłku nie pobiera.
    zasilek: Decimal | None
    # Podstawa składek społecznych z etatu. `None` znaczy, że osoba nie jest pracownikiem.
    podstawa_etatu: Decimal | None
    # Przychód z działalności w tym miesiącu. `None` znaczy, że nie wiadomo, więc nie da się ocenić zwolnienia.
    przychod: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneKwotowe:
    miesiac: Okres
    # Wynik zwolnienia z zasiłkiem: gdy `True`, składka kwotowa się nie liczy, a `powod_zwolnienia` trafia do wyniku.
    zwolniony: bool
    powod_zwolnienia: str


@dataclass(frozen=True, slots=True)
class PrzychodyRyczaltu:
    # Przychody od 1 stycznia roku, ze wszystkich działalności tej osoby, po udziale wspólnika.
    przychody: Decimal
    # Cztery wyłączenia z art. 81 ust. 2zd. Są rozłączne i zawarte w `przychody`.
    zbycie: Decimal
    zawieszenie: Decimal
    miesiace_zwolnione: Decimal
    bez_podatku: Decimal
    # Składki społeczne zapłacone i nieodliczone gdzie indziej, bez składek z miesięcy zwolnionych (art. 81 ust. 2g).
    skladki: Decimal


@dataclass(frozen=True, slots=True)
class DaneSkladkiRyczaltowej:
    miesiac: Okres
    biezace: PrzychodyRyczaltu
    # Podany tylko po oświadczeniu z art. 81 ust. 2h. Wtedy do progów liczy się przychód poprzedniego roku.
    poprzedni_rok: PrzychodyRyczaltu | None
    zwolniony: bool
    powod_zwolnienia: str


@dataclass(frozen=True, slots=True)
class MiesiacDochodu:
    miesiac: Okres
    # Przychody i koszty całe, po udziale wspólnika. Wyłączenia są zawarte w tych kwotach.
    przychody: Decimal
    koszty: Decimal
    # Końcowy minus początkowy remanent, zero gdy nie robiono spisu.
    roznica_remanentu: Decimal
    przychody_zbycia: Decimal
    koszty_zbycia: Decimal
    # Odpisy zbytych środków zaliczone do kosztów przed 1.01.2022.
    odpisy_sprzed_2022: Decimal
    przychody_zawieszenia: Decimal
    koszty_zawieszenia: Decimal
    # Przychody i koszty wolne od PIT, których wyjątek nie obejmuje.
    przychody_bez_podatku: Decimal
    koszty_bez_podatku: Decimal
    # Przychody i koszty innych działalności tej osoby.
    inne_przychody: Decimal
    inne_koszty: Decimal
    # Składki społeczne zapłacone w miesiącu, nieujęte w kosztach.
    skladki: Decimal
    # Miesiąc zwolniony z art. 82 ust. 8 do 9a nie wchodzi do dochodu.
    zwolniony: bool


@dataclass(frozen=True, slots=True)
class DaneSkladkiDochodowej:
    miesiac: Okres
    # Miesiące z tytułem od początku roku składkowego do miesiąca poprzedniego. Pusta krotka to pierwszy miesiąc
    # działalności albo styczeń po zmianie formy. Dla stycznia to cały poprzedni rok.
    miesiace: tuple[MiesiacDochodu, ...]
    # Limit zaliczki na podatek, obowiązuje tylko przy skali. Przy podatku liniowym brak limitu to `None`.
    limit_zaliczki: Decimal | None
    zwolniony: bool
    powod_zwolnienia: str


# Rodzaj wpisu w rdzeniu dla kwot i oświadczeń składki zdrowotnej właściciela.
RODZAJ_WPISOW: str = "zus_zdrowotna"


class KodKwoty(Enum):
    SWIADCZENIE = auto()
    ZASILEK_MACIERZYNSKI = auto()
    INNE_PRZYCHODY = auto()
    INNE_KOSZTY = auto()
    PRZYCHOD_ZAWIESZENIA = auto()
    KOSZT_ZAWIESZENIA = auto()
    ODPISY_SPRZED_2022 = auto()
    SPOLECZNE_W_KOSZTACH = auto()


class KodOswiadczenia(Enum):
    INNE_DZIALALNOSCI = auto()
    JEDYNY_TYTUL = auto()
    PRZYCHOD_POPRZEDNIEGO_ROKU = auto()
    ZBYCIE_W_ROCZNEJ = auto()
    ZALEGLOSCI_ZUS = auto()


# Nazwy w formularzu i w zdaniach wyniku. Każdy kod ma nazwę, bo formularz nie pokaże wartości bez niej.
NAZWY_KWOT: dict[KodKwoty, str] = {
    KodKwoty.SWIADCZENIE: "Emerytura albo renta",
    KodKwoty.ZASILEK_MACIERZYNSKI: "Zasiłek macierzyński",
    KodKwoty.INNE_PRZYCHODY: "Inne przychody z działalności",
    KodKwoty.INNE_KOSZTY: "Inne koszty działalności",
    KodKwoty.PRZYCHOD_ZAWIESZENIA: "Przychód z dni zawieszenia",
    KodKwoty.KOSZT_ZAWIESZENIA: "Koszt z dni zawieszenia",
    KodKwoty.ODPISY_SPRZED_2022: "Odpisy środka trwałego sprzed 2022 roku",
    KodKwoty.SPOLECZNE_W_KOSZTACH: "Składki społeczne w kosztach",
}

NAZWY_OSWIADCZEN: dict[KodOswiadczenia, str] = {
    KodOswiadczenia.INNE_DZIALALNOSCI: "Inne działalności",
    KodOswiadczenia.JEDYNY_TYTUL: "Jedyny tytuł do ubezpieczenia",
    KodOswiadczenia.PRZYCHOD_POPRZEDNIEGO_ROKU: "Podstawa z przychodu poprzedniego roku",
    KodOswiadczenia.ZBYCIE_W_ROCZNEJ: "Zbycie majątku w roku",
    KodOswiadczenia.ZALEGLOSCI_ZUS: "Zaległości w składkach ZUS",
}


@dataclass(frozen=True, slots=True)
class PytanieWplat:
    # Brak wspólnika to właściciel JDG. Oba okresy działają łącznie, a brak obu to odmowa.
    wspolnik_id: str | None
    zaplacone: Okres | None
    naleznosc: Okres | None


@dataclass(frozen=True, slots=True)
class SkladkaZaplacona:
    rodzaj: RodzajSkladki
    data: date
    # `None` to składka przeniesiona z wpisu ręcznego, która nie ma okresu należności.
    okres_naleznosci: Okres | None
    kwota: Decimal
    # `None` to osoba, o którą pytano. Liczba to osoba współpracująca właściciela JDG.
    osoba_id: int | None


@dataclass(frozen=True, slots=True)
class ZapiszKwoteZdrowotnej:
    osoba_id: int
    kod: KodKwoty
    okres: Okres
    kwota: Decimal
    zrodlo: str


@dataclass(frozen=True, slots=True)
class ZapiszOswiadczenieZdrowotnej:
    osoba_id: int
    kod: KodOswiadczenia
    okres: Okres
    wartosc: bool
    data_oswiadczenia: date


@dataclass(frozen=True, slots=True)
class WpisZdrowotnej:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class ZasilekMacierzynski:
    od: date
    do: date
    kwota_miesieczna: Decimal


@dataclass(frozen=True, slots=True)
class DaneRoczneDochodowe:
    rok: Okres
    # Miesiące roku z przychodami i kosztami. Jedna pozycja na cały rok też wystarcza.
    miesiace: tuple[MiesiacDochodu, ...]
    # Miesiące podlegania w roku kalendarzowym, bez miesięcy z art. 82 ust. 8 do 9a.
    miesiace_podlegania: int
    # Zbycie wchodzi do rocznej podstawy tylko z oświadczeniem z art. 81 ust. 2ze.
    uwzglednij_zbycie: bool
    # Limit z art. 82 ust. 10 pkt 2. `None` znaczy, że limitu nie ma.
    limit_podatku: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneRoczneRyczaltu:
    rok: Okres
    przychody: PrzychodyRyczaltu
    # Miesiące podlegania w roku kalendarzowym, bez miesięcy z art. 82 ust. 8 do 9b.
    miesiace_podlegania: int


@dataclass(frozen=True, slots=True)
class DaneRokuWspolnika:
    # Składki miesięczne wspólnika spółki z o.o., po jednej za każdy miesiąc roku.
    miesiace: tuple[Obliczenie, ...]
