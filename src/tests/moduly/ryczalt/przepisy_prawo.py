"""Przepisy ryczałtu do testów prawa do ryczałtu: limit i dzień kursu z DU/1998/930 (t.j. DU/2025/843).

Wartości i dzień kursu są z tekstu ustawy, a nie z kodu programu. Obcy klucz daje KeyError, bo test nie ma innych przepisów.
Przesunięcie terminu omija tylko soboty i niedziele, bo w tych przypadkach nie ma dni wolnych od pracy.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.ryczalt.podstawy import U_4_2, U_6_4_1A
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Termin, Wartosc

_LIMIT_PODSTAWA = (U_6_4_1A,)
_TERMIN_PODSTAWA = (U_4_2,)


def _nastepny_roboczy(dzien: date) -> date:
    while dzien.weekday() >= 5:
        dzien += timedelta(days=1)
    return dzien


class PrzepisyRyczaltu:
    """Protokół `Przepisy` tylko dla kluczy prawa do ryczałtu."""

    stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz != "ryczalt.limit_przychodu_eur":
            raise KeyError(klucz)
        return Wartosc(
            klucz,
            "Limit przychodu dla ryczałtu",
            Decimal("2000000"),
            Jednostka.EUR,
            Okno(date(2024, 4, 11), None),
            _LIMIT_PODSTAWA,
        )

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz != "ryczalt.dzien_kursu_limitu":
            raise KeyError(klucz)
        # Kurs z pierwszego dnia roboczego października roku poprzedzającego rok podatkowy, art. 4 ust. 2.
        ustawowy = date(zdarzenie.year - 1, 10, 1)
        return Termin(
            klucz,
            "Dzień kursu euro do limitu przychodu dla ryczałtu",
            None,
            ustawowy,
            _nastepny_roboczy(ustawowy),
            _TERMIN_PODSTAWA,
        )
