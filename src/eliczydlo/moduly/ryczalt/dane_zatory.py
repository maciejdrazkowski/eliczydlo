"""Dane zatorów płatniczych ryczałtu: pozycje dokumentów, stan z poprzednich okresów i wejście reguły.

Zator to wierzytelność albo zobowiązanie, którego nie uregulowano w terminie. Przepisy o tym są w art. 11 ust. 4 do 21
ustawy o zryczałtowanym podatku dochodowym. Kwoty są w złotych, a udział wspólnika w postaci licznika i mianownika.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu
from eliczydlo.silnik.okres import Okres


class RodzajZatoru(Enum):
    WIERZYTELNOSC = "wierzytelnosc"
    ZOBOWIAZANIE = "zobowiazanie"


@dataclass(frozen=True, slots=True)
class ZaplataZatoru:
    # Zapłata albo zbycie wierzytelności, brutto.
    dzien: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ResztaZatoru:
    # Zmniejszenie, którego nie odliczono. `rok_prawa` to rok, za który powstało prawo do zmniejszenia.
    rok_prawa: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class StanZatoru:
    # Kwota przyjęta w okresie prawa, już po udziale.
    ujeto: Decimal
    # Część `ujeto` rozliczona zapłatami w okresach między okresem prawa a tym okresem.
    splacono: Decimal
    # Wierzytelność: najwyżej jedna. Zobowiązanie: po jednej na rok zapłaty.
    reszty: tuple[ResztaZatoru, ...]
    # Zeznanie za rok prawa: dzień pierwszego złożenia. W tym samym roku: termin wpłaty okresu prawa.
    dzien_zlozenia: date


@dataclass(frozen=True, slots=True)
class PozycjaZatoru:
    # Klucz: 's<id>' faktura sprzedaży, 'z<id>' faktura zakupu, 'r<id>' dokument wpisany ręcznie.
    klucz: str
    # Numer do opisu na ekranie.
    numer: str
    rodzaj: RodzajZatoru
    # Wierzytelność: część zaliczona do przychodu. Zobowiązanie: wartość do zapłaty.
    kwota: Decimal
    # Cała kwota dokumentu, do której odnoszą się zapłaty.
    brutto: Decimal
    # Termin z dokumentu, a gdy łamie ustawę o opóźnieniach, termin ustawowy.
    termin_zaplaty: date
    # Późniejsza z dat faktury i umowy.
    data_dokumentu: date
    zaplaty: tuple[ZaplataZatoru, ...]
    # Udział wspólnika z ostatniego dnia okresu prawa, u właściciela JDG 1 do 1.
    udzial_licznik: Decimal
    udzial_mianownik: Decimal
    # Decyzja podatnika. Przy zobowiązaniu zawsze True.
    korzysta: bool
    # Tylko zobowiązanie. None przy wierzytelności albo bez odpowiedzi.
    zakup_towaru: bool | None
    # Stan z ostatniego dnia miesiąca przed złożeniem zeznania.
    dluznik_w_postepowaniu: bool | None
    dzialalnosc_w_polsce: bool | None
    powiazani: bool | None
    # Tylko wierzytelność.
    w_kosztach_pit: bool | None
    przychod_kasowy: bool | None
    # Dzień przychodu kasowego z art. 14c ust. 2 pkt 1 albo 2 ustawy o PIT. None oznacza przychód przy zapłacie.
    dzien_przychodu_kasowego: date | None
    # None oznacza, że pozycji nie ujęto w okresie sprzed tego okresu.
    stan: StanZatoru | None


@dataclass(frozen=True, slots=True)
class DaneZatorow:
    okres: Okres
    # Zeznanie: dzień złożenia zeznania albo jego korekty, od którego zależy, czy prawo w tym zeznaniu już powstało
    # (art. 11 ust. 13). Wpłata: termin wpłaty okresu.
    dzien_zlozenia: date
    # 31 grudnia roku likwidacji albo roku przed zmianą formy. None oznacza, że rozliczenia trwają.
    koniec_rozliczen: date | None
    # Przychód już po odliczeniach z kroku odliczeń.
    czesci: tuple[CzescRyczaltu, ...]
    # Przychód części przed odliczeniami, w tej samej kolejności co `czesci`. Dzieli się po nich zwiększenie.
    wagi: tuple[Decimal, ...]
    pozycje: tuple[PozycjaZatoru, ...]
