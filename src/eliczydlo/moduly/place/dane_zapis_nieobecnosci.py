"""Polecenia zapisu nieobecności: przerwy, zasiłki z obliczeń 2-4 do 2-6, dzień wypłaty, wniosek o wyrównanie i cofnięcia.

Plik stoi osobno, bo polecenia zasiłków zawierają typy z 2-4 do 2-6, a te czytają `dane_nieobecnosci`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_choroba import PolecenieChoroby
from eliczydlo.moduly.place.dane_macierzynski import PolecenieMacierzynskiego
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci
from eliczydlo.moduly.place.dane_opieka import PolecenieOpieki
from eliczydlo.moduly.place.dane_platnik import DaneWyplacajacego
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class DodajPrzerwe:
    umowa_id: int
    kod: KodNieobecnosci
    okres: Okres


@dataclass(frozen=True, slots=True)
class ZapiszChorobe:
    polecenie: PolecenieChoroby
    wyplacajacy: DaneWyplacajacego
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class ZapiszMacierzynski:
    polecenie: PolecenieMacierzynskiego
    wyplacajacy: DaneWyplacajacego
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class ZapiszOpieke:
    polecenie: PolecenieOpieki
    wyplacajacy: DaneWyplacajacego
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class OznaczWyplate:
    nieobecnosc_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class CofnijNieobecnosc:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZlozWniosek:
    umowa_id: int
    porod: date
    zlozono: date
    miesiac: Okres
    lista_id: int | None
    rodzicielski_poza_firma: bool


@dataclass(frozen=True, slots=True)
class CofnijWniosek:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WniosekWyrownania:
    """Wniosek o wyrównanie do 100 procent. `cofniety` znaczy, że istnieje wpis cofający ten wniosek."""

    id: int
    umowa_placowa_id: int
    data_porodu: date
    zlozono: date
    miesiac_naleznosci: str
    zasilek_nieobecnosc_id: int | None
    cofniety: bool


@dataclass(frozen=True, slots=True)
class WynikZapisuNieobecnosci:
    """Co zapisano: wiersze zasiłków, wiersze 331 z listy i suma kwot zapisanych do wypłaty."""

    wiersze: tuple[int, ...]
    wynagrodzenia_331: tuple[int, ...]
    kwota: Decimal
