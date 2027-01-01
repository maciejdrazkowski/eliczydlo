"""Dane przychodu z art. 14 ust. 2 PIT: rodzaj przychodu i pola, które czyta jego reguła."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajPrzychoduInnego(Enum):
    DOTACJA = auto()
    KARA_UMOWNA = auto()
    ODSETKI_RACHUNKU = auto()
    ZOBOWIAZANIE_UMORZONE = auto()
    ZOBOWIAZANIE_PRZEDAWNIONE = auto()
    WIERZYTELNOSC_ZWROCONA = auto()
    SWIADCZENIE_NIEODPLATNE = auto()
    WYNAGRODZENIE_PPE = auto()
    WYNAGRODZENIE_PLATNIKA = auto()


@dataclass(frozen=True, slots=True)
class DanePrzychoduInnego:
    rodzaj: RodzajPrzychoduInnego
    # Otrzymana, umorzona, zwrócona albo wartość rynkowa świadczenia z art. 11 ust. 2 i 2a.
    kwota: Decimal
    # Odpowiedź użytkownika, np. świadczenie od rodziny z art. 21 ust. 1 pkt 125. Zwolnienie wyłącza całą kwotę.
    zwolnione_art_21: bool
    # Dotacja na środek trwały, od której odpisy amortyzacyjne są wyłączone z przychodu, art. 14 ust. 2 pkt 2.
    na_srodek_trwaly: bool | None
    # Pieniądze agencji wykonawczej, która dostała je na ten cel z budżetu państwa, art. 14 ust. 3 pkt 13.
    z_agencji_z_budzetu: bool | None
    # Dzień oświadczenia o zaliczeniu dotacji do przychodów, art. 14 ust. 9. Brak daty znaczy brak oświadczenia.
    data_oswiadczenia: date | None
    # Postępowanie restrukturyzacyjne albo upadłościowe, albo pożyczka z Funduszu Pracy.
    umorzenie_wylaczone: bool | None
    # Zapłacona część świadczenia nieodpłatnego, 0 znaczy bez opłaty.
    odplatnosc: Decimal | None
    # Cała wierzytelność, z której zwrócono część.
    wierzytelnosc_ogolem: Decimal | None
    # Część wierzytelności zaliczona wcześniej do kosztów uzyskania przychodów.
    odpisano_w_kosztach: Decimal | None
