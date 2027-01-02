"""Dane odliczeń od dochodu: wejścia reguł `pit.odliczenie_ikze` i `pit.ulga_rehabilitacyjna`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class DaneIkze:
    # Suma wpłat na IKZE w roku bez wypłat transferowych. Ujemnej sumy reguła nie przyjmuje.
    wplaty: Decimal
    # Osoba prowadziła pozarolniczą działalność choćby część roku, art. 8 ust. 6 ustawy o systemie ubezpieczeń
    # społecznych. Wtedy obowiązuje wyższy limit.
    prowadzi_dzialalnosc: bool


class RodzajDarowizny(Enum):
    # Darowizny w limicie z art. 26 ust. 1 pkt 9 i ust. 5: pożytku publicznego, kultu, krwi, kształcenia i odbudowy.
    POZYTEK = auto()
    KULT = auto()
    KREW = auto()
    KSZTALCENIE = auto()
    ODBUDOWA = auto()
    # Darowizny z odrębnych ustaw, poza limitem 6 % dochodu (art. 26 ust. 6b i 6d).
    ODREBNA = auto()


@dataclass(frozen=True, slots=True)
class DarowiznaRoku:
    rodzaj: RodzajDarowizny
    # Kwota w złotych. Przy krwi jest None, bo kwotę liczy rekompensata za litr.
    kwota: Decimal | None
    # Litry oddanej krwi, tylko przy krwi.
    litry: Decimal | None
    # Obdarowany jest osobą fizyczną albo producentem z art. 26 ust. 5 pkt 2. None oznacza brak odpowiedzi.
    obdarowany_wylaczony: bool | None
    # Darowizna jest kosztem uzyskania przychodów (art. 26 ust. 6f). None oznacza brak odpowiedzi.
    w_kosztach: bool | None


@dataclass(frozen=True, slots=True)
class DaneOdliczen:
    # Składki na związki zawodowe zapłacone w roku.
    zwiazki: Decimal
    # Wydatki na internet w roku. Ujemnej kwoty reguła nie przyjmuje.
    internet: Decimal
    # Rok, w którym odliczono ulgę na internet po raz pierwszy. None, gdy jej nie odliczano.
    internet_pierwszy_rok: int | None
    darowizny: tuple[DarowiznaRoku, ...]
    # Dochód z art. 9 przed składkami, a przy ryczałcie przychód. Od niego liczy się limit darowizn.
    dochod: Decimal


class RodzajRehabilitacji(Enum):
    # Pieluchomajtki i podobne wyroby: art. 26 ust. 7a pkt 3a, wspólny limit na rodzaj.
    PIELUCHOMAJTKI = auto()
    # Przewodnik osoby niewidomej albo z niepełnosprawnością narządu ruchu: pkt 7, wspólny limit na rodzaj.
    PRZEWODNIK = auto()
    # Utrzymanie psa asystującego: pkt 8, wspólny limit na rodzaj.
    PIES_ASYSTUJACY = auto()
    # Używanie samochodu osobowego: pkt 14, wspólny limit na rodzaj.
    SAMOCHOD = auto()
    # Leki: pkt 12, próg liczy się osobno dla każdego miesiąca.
    LEKI = auto()
    # Pozostałe wydatki z ust. 7a, które nie mają limitu.
    BEZ_LIMITU = auto()


@dataclass(frozen=True, slots=True)
class WydatekRehabilitacyjny:
    rodzaj: RodzajRehabilitacji
    kwota: Decimal
    # Dofinansowanie z funduszy albo NFZ, odejmowane od kwoty (ust. 7b). Nie może być większe niż kwota.
    dofinansowanie: Decimal
    # Tylko przy lekach: miesiąc poniesienia wydatku, bo próg 100 zł liczy się co miesiąc.
    miesiac: int | None
    # Orzeczenie osoby, której dotyczy wydatek (ust. 7d albo 7g). None to brak odpowiedzi, a nie „nie”.
    orzeczenie: bool | None
    # Dochód osoby na utrzymaniu w limicie (ust. 7e). True także, gdy tą osobą jest podatnik. None to brak odpowiedzi.
    dochod_osoby_w_limicie: bool | None


@dataclass(frozen=True, slots=True)
class DaneRehabilitacji:
    wydatki: tuple[WydatekRehabilitacyjny, ...]


@dataclass(frozen=True, slots=True)
class PytanieOdliczen:
    rok: int
    # None to właściciel JDG. Przy spółce cywilnej to wspólnik, którego odliczenia się liczy.
    wspolnik_id: str | None
    # Przychód roku przy ryczałcie, a przy pozostałych formach dochód z art. 9. Od niego liczy się limit darowizn.
    dochod: Decimal
    # Forma, której zeznanie dotyczy. None oznacza formę roku, gdy była jedna.
    opodatkowanie: Opodatkowanie | None


@dataclass(frozen=True, slots=True)
class OdliczeniaRoku:
    ikze: Obliczenie
    # None, gdy przy podatku liniowym ten rodzaj odliczeń nie dotyczy.
    pozostale: Obliczenie | None
    # None, gdy przy podatku liniowym ulgi rehabilitacyjnej nie ma.
    rehabilitacja: Obliczenie | None


@dataclass(frozen=True, slots=True)
class WierszOdliczenia:
    id: int
    data: date | None
    rodzaj: str
    opis: str
    kwota: Decimal | None
    litry: Decimal | None


@dataclass(frozen=True, slots=True)
class ListaOdliczen:
    wiersze: tuple[WierszOdliczenia, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikOdliczenia:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class DodajIkze:
    data: date
    kwota: Decimal
    wspolnik: str | None


@dataclass(frozen=True, slots=True)
class DodajZwiazki:
    data: date
    kwota: Decimal
    wspolnik: str | None


@dataclass(frozen=True, slots=True)
class DodajInternet:
    rok: int
    kwota: Decimal
    # Rok, w którym odliczono ulgę po raz pierwszy. Przy kwocie dodatniej wymagany.
    pierwszy_rok: int | None
    wspolnik: str | None


@dataclass(frozen=True, slots=True)
class DodajDarowizne:
    data: date
    rodzaj: RodzajDarowizny
    kwota: Decimal | None
    # Litry krwi, tylko przy krwi.
    litry: Decimal | None
    obdarowany: str | None
    identyfikator: str | None
    kraj: str | None
    obdarowany_wylaczony: bool | None
    w_kosztach: bool | None
    wspolnik: str | None


@dataclass(frozen=True, slots=True)
class DodajRehabilitacje:
    data: date
    rodzaj: RodzajRehabilitacji
    kwota: Decimal
    dofinansowanie: Decimal
    orzeczenie: bool | None
    dochod_osoby_w_limicie: bool | None
    wspolnik: str | None


@dataclass(frozen=True, slots=True)
class CofnijOdliczenie:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazOdliczenia:
    rok: int
    wspolnik: str | None


@dataclass(frozen=True, slots=True)
class UzupelnijDarowizne:
    # None = bez zmiany: pole zostaje takie, jakie było we wpisie cofanym przy uzupełnieniu.
    id: int
    obdarowany_wylaczony: bool | None
    w_kosztach: bool | None
    kraj: str | None


@dataclass(frozen=True, slots=True)
class DarowiznaZalacznika:
    # Kwotę krwi liczy reguła z litrów, a pozostałe darowizny biorą kwotę z wpisu. Kraj jest pusty tylko przy krwi.
    id: int
    rodzaj: RodzajDarowizny
    obdarowany: str | None
    identyfikator: str | None
    kraj: str | None
    kwota: Decimal
