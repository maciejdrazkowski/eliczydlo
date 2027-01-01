"""Dane terminu zapłaty w umowie między firmami: to, co czyta reguła, formularz i wynik usługi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ordynacja.dane_handlowe import RodzajDluznika
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class DaneTerminuZaplaty:
    dluznik: RodzajDluznika
    # Dłużnik to duży przedsiębiorca, wierzyciel mikro, mały albo średni.
    duzy_wobec_mniejszego: bool
    # Dzień otrzymania towaru lub usługi.
    otrzymanie: date
    # Dzień doręczenia faktury; None znaczy, że nie da się ustalić.
    doreczenie: date | None
    # Koniec badania towaru z umowy; None znaczy, że umowa go nie przewiduje.
    badanie_zakonczone: date | None
    # Ostatni dzień zapłaty według umowy, osobno dla każdej raty.
    termin_umowny: date
    # Dłuższy termin wyraźnie ustalony i nie rażąco nieuczciwy; None znaczy, że nie oceniono.
    dluzszy_uzgodniony: bool | None


@dataclass(frozen=True, slots=True)
class SprawdzTerminZaplaty:
    # Dzień zawarcia umowy; to on wybiera obowiązujący przepis.
    zawarcie: date
    dluznik: RodzajDluznika
    duzy_wobec_mniejszego: bool
    otrzymanie: date
    doreczenie: date | None
    badanie_zakonczone: date | None
    termin_umowny: date
    dluzszy_uzgodniony: bool | None


@dataclass(frozen=True, slots=True)
class WynikTerminuZaplaty:
    najpozniejszy_dzien_zaplaty: date
    pierwszy_dzien_opoznienia: date
    limit: date
    przekracza_limit: bool
    termin_ustawowy: bool
    mozna_odstapic: bool
    obliczenie: Obliczenie
