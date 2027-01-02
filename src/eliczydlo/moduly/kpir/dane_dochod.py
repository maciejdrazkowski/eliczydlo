"""Dane przychodów, kosztów i dochodu KPiR (N03-1-5): sumy okresu, spis z pozycjami i dochód roczny. Bez SQL i reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir.dane_spis import RodzajSpisu
from eliczydlo.moduly.kpir.dane_wpis import OznaczenieWpisu


@dataclass(frozen=True, slots=True)
class DaneDochoduRocznego:
    przychod: Decimal
    spis_poczatkowy: Decimal
    zakup_towarow: Decimal
    koszty_uboczne: Decimal
    spis_koncowy: Decimal
    razem_wydatki: Decimal
    # Suma `w_tym_natura`, która odejmuje się od kosztów.
    natura: Decimal


@dataclass(frozen=True, slots=True)
class PrzychodyIKoszty:
    przychod: Decimal
    koszty: Decimal
    roznica_remanentu: Decimal
    w_tym_przychody_kasowe: Decimal
    w_tym_koszty_kasowe: Decimal
    # None oznacza, że jest wpis bez oznaczenia, więc tej kwoty nie da się policzyć.
    w_tym_zbycie_przychod: Decimal | None
    w_tym_zbycie_koszt: Decimal | None
    w_tym_spoleczne_wlasciciela: Decimal | None
    w_tym_zdrowotna_wlasciciela: Decimal | None


@dataclass(frozen=True, slots=True)
class PrzychodDniaKsiegi:
    dzien: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PozycjaZeSpisu:
    id: int
    nazwa: str
    stawka_vat: Decimal | None
    wartosc: Decimal


@dataclass(frozen=True, slots=True)
class SpisZPozycjami:
    id: int
    dzien: date
    rodzaj: RodzajSpisu
    pozycje: tuple[PozycjaZeSpisu, ...]


@dataclass(frozen=True, slots=True)
class UstalOznaczenie:
    wpisy: tuple[int, ...]
    oznaczenie: OznaczenieWpisu


@dataclass(frozen=True, slots=True)
class PokazBezOznaczenia:
    rok: int


@dataclass(frozen=True, slots=True)
class PokazDochod:
    rok: int


@dataclass(frozen=True, slots=True)
class PodgladOznaczenia:
    liczba: int
    suma: Decimal


@dataclass(frozen=True, slots=True)
class WierszBezOznaczenia:
    id: int
    lp: int
    data: date
    opis: str
    przychod: Decimal
    koszt: Decimal


@dataclass(frozen=True, slots=True)
class WynikBezOznaczenia:
    wiersze: tuple[WierszBezOznaczenia, ...]
    uwagi: tuple[str, ...]
