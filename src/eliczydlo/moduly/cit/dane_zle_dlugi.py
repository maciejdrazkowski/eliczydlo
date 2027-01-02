"""Dane ulgi na złe długi CIT (art. 18f): pozycje rozrachunków, powroty i reszty z lat poprzednich oraz polecenia operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.cit.dane_roznice import ZrodloPrzychodow
from eliczydlo.silnik.okres import Okres


class StronaDlugu(Enum):
    WIERZYCIEL = "wierzyciel"
    DLUZNIK = "dluznik"


@dataclass(frozen=True, slots=True)
class PozycjaZlegoDlugu:
    rozrachunek_id: int
    strona: StronaDlugu
    # Kwota ujęta w przychodach należnych albo kosztach, bez odliczonego VAT.
    kwota_ujeta: Decimal
    # Pełna kwota rozrachunku brutto.
    kwota_transakcji: Decimal
    # Nieuregulowana część na dzień oceny, brutto.
    nieuregulowane: Decimal
    termin: date
    # Późniejsza z dat faktury i umowy.
    data_dokumentu: date
    powiazany: bool | None
    postepowanie: bool | None
    opodatkowana_w_polsce: bool | None
    w_kosztach_inaczej: bool
    wybrana: bool


@dataclass(frozen=True, slots=True)
class PowrotZlegoDlugu:
    rozrachunek_id: int
    strona: StronaDlugu
    # Wierzyciel: kwota naprawdę odliczona w danym roku. Dłużnik: kwota doliczona.
    skorygowano: Decimal
    # Nieuregulowana część brutto na dzień oceny roku korekty.
    podstawa_korekty: Decimal
    # Część podstawy uregulowana albo zbyta w rozliczanym roku.
    uregulowano: Decimal


@dataclass(frozen=True, slots=True)
class ResztaZlegoDlugu:
    rozrachunek_id: int
    strona: StronaDlugu
    koniec_roku_powstania: date
    reszta: Decimal
    podstawa_korekty: Decimal
    nieuregulowane: Decimal


@dataclass(frozen=True, slots=True)
class DaneZlychDlugow:
    poczatek_roku: date
    koniec_okresu: date
    dzien_oceny: date
    pozycje: tuple[PozycjaZlegoDlugu, ...]
    powroty: tuple[PowrotZlegoDlugu, ...]
    reszty: tuple[ResztaZlegoDlugu, ...]


@dataclass(frozen=True, slots=True)
class UjmijZlyDlug:
    rozrachunek_id: int
    okres: Okres
    zrodlo: ZrodloPrzychodow
    postepowanie: bool | None
    opodatkowana_w_polsce: bool | None
    w_kosztach_inaczej: bool
    wybrana: bool
    # Wypełnić trzeba tylko dla pozycji z bilansu otwarcia, która nie ma faktury w księgach.
    data_dokumentu: date | None
    kwota_ujeta: Decimal | None


@dataclass(frozen=True, slots=True)
class CofnijZlyDlug:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazZleDlugi:
    okres: Okres


@dataclass(frozen=True, slots=True)
class KandydatZlegoDlugu:
    rozrachunek_id: int
    kontrahent_id: int | None
    numer_dokumentu: str | None
    strona: StronaDlugu
    termin: date | None
    dzien_90: date | None
    kwota_ujeta: Decimal | None
    nieuregulowane: Decimal
    odpowiedzi_pelne: bool
    uwaga: str | None


@dataclass(frozen=True, slots=True)
class ListaZlychDlugow:
    kandydaci: tuple[KandydatZlegoDlugu, ...]
    uwagi: tuple[str, ...]
