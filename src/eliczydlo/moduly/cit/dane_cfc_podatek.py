"""Dane podatku od dochodów zagranicznych jednostek kontrolowanych CIT i jego zeznania: kwoty, polecenia i wyniki usługi.

Pola `DanePodatkuCfc` biorą się z `jednostki_cfc` (N09-2-9); `punkt` to numer punktu art. 24a ust. 3 z wyniku statusu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_cfc import PanstwoCfc


@dataclass(frozen=True, slots=True)
class KwotaZLat:
    # Kwota nieodliczona po zamkniętym roku, z rokiem powstania. Wiek liczy reguła od roku podatkowego jednostki.
    rok_powstania: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DanePodatkuCfc:
    panstwo: PanstwoCfc
    punkt: int
    dochod: Decimal
    aktywa_pasywne: Decimal
    udzial_w_zysku: Decimal
    dni_kontroli: int
    dni_roku: int
    liczba_podatnikow: int
    udzial_wykazany: bool
    udzial_dowiedziony: Decimal | None
    dywidenda: Decimal
    dochod_ze_zbycia: Decimal
    nieodliczone_z_lat: tuple[KwotaZLat, ...]
    podatek_zagraniczny: Decimal
    podatek_jednostki_zaleznej: Decimal
    koniec_roku: date
    # Dochód tej jednostki wszedł już do podstawy z pkt 1 do 3 albo 5 w latach wcześniejszych. Wyłącza to 8 % przy pkt 4.
    dochod_uwzgledniony_wczesniej: bool = False


@dataclass(frozen=True, slots=True)
class ZapiszNieodliczoneCfc:
    # Stan po zamkniętym roku `rok_stanu`: ile kwoty z roku `rok_powstania` zostało do odliczenia w następnych latach.
    jednostka: str
    rok_stanu: int
    rok_powstania: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class OdnotujZeznanieCfc:
    cfc_id: int
    dzien: date
    numer: str | None


@dataclass(frozen=True, slots=True)
class WynikZapisuCfc:
    id: int
    zdanie: str


# Jeden wiersz listy: przydział wpłat na jednostkę. `podatek` i `zostalo` są `None`, gdy podatku nie da się policzyć.
@dataclass(frozen=True, slots=True)
class WierszPodatkuCfc:
    id: int
    nazwa: str
    podatek: Decimal | None
    wplacono: Decimal
    zostalo: Decimal | None
    zlozono: date | None
    powod: str


# `nadwyzka` to wpłaty rodzaju `cit_cfc` ponad sumę podatków wszystkich jednostek, pokazane osobno od wierszy.
@dataclass(frozen=True, slots=True)
class ListaPodatkuCfc:
    wiersze: tuple[WierszPodatkuCfc, ...]
    nadwyzka: Decimal
    uwagi: tuple[str, ...]
