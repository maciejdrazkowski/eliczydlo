"""Dane przelewu na rachunek spoza wykazu podatników VAT i oświadczenia o rachunku banku."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class WynikWykazu(Enum):
    JEST = auto()
    NIE_MA = auto()
    NIE_SPRAWDZONO = auto()


@dataclass(frozen=True, slots=True)
class DaneRachunku:
    dostawca_czynny: bool
    kontrahent_przedsiebiorca: bool
    # Cała transakcja w złotych, bez względu na liczbę płatności, bo próg dotyczy wartości transakcji.
    wartosc_transakcji: Decimal
    # Wynik wykazu na dzień zlecenia przelewu, bo to ten dzień decyduje o rachunku.
    wykaz: WynikWykazu
    mpp: bool
    rozlicza_nabywca: bool
    rachunek_banku_z_informacja: bool
    zlecenie: date
    # Pierwszy przelew na ten rachunek, od niego biegnie termin zawiadomienia.
    pierwsza_zaplata: date
    # Dzień złożenia zawiadomienia ZAW-NR, None gdy nie złożono.
    zawiadomienie: date | None


@dataclass(frozen=True, slots=True)
class DaneDniaWykazu:
    dzien: date
    # Dzień z zegara usługi, zapisany przy sprawdzeniu, bo od niego zależy najwcześniejszy dzień wykazu.
    zapytanie: date


@dataclass(frozen=True, slots=True)
class ZapiszRachunekBanku:
    rachunek: str
    od: date
    # True: bank albo SKOK podał, że rachunek jest rachunkiem z art. 117ba § 3 pkt 3 Ordynacji.
    z_informacja: bool
