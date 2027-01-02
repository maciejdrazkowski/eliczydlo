"""Dane korekty rocznej VAT i sprzedaży środka trwałego: wejścia reguł i polecenia. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_okres import RodzajOkresu
from eliczydlo.moduly.vat.dane_proporcja import RodzajProporcji


@dataclass(frozen=True, slots=True)
class SrodekKorekty:
    id: int
    nazwa: str
    # W korekcie rocznej już pomnożony przez proporcję drugiego rodzaju, tak jak podatek mieszany.
    podatek: Decimal
    wartosc_poczatkowa: Decimal
    nieruchomosc: bool
    rok_oddania: int
    proporcja_przy_nabyciu: Decimal


@dataclass(frozen=True, slots=True)
class DaneKorektyRocznej:
    rodzaj: RodzajProporcji
    rok: int
    # Podatek od zakupów mieszanych roku bez środków z listy, już pomnożony przez proporcję drugiego rodzaju.
    podatek_mieszany: Decimal
    proporcja_wstepna: Decimal
    proporcja_roku: Decimal
    srodki: tuple[SrodekKorekty, ...]
    rezygnacja: bool
    koniec_dzialalnosci: date | None
    rodzaj_okresu: RodzajOkresu


@dataclass(frozen=True, slots=True)
class DaneSprzedazySrodka:
    srodek: SrodekKorekty
    dzien_sprzedazy: date
    # None: nie wiadomo, czy sprzedaż była opodatkowana.
    opodatkowana: bool | None


@dataclass(frozen=True, slots=True)
class KorektaRoczna:
    rok: int
    rezygnacja: bool


@dataclass(frozen=True, slots=True)
class SprzedajSrodek:
    srodek_id: int
    dzien: date
    opodatkowana: bool | None
