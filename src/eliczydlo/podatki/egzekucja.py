"""Koszty egzekucji administracyjnej według art. 64 ustawy o postępowaniu egzekucyjnym w administracji.

Opłata egzekucyjna liczy się od sumy należności, odsetek i kosztów upomnienia, z limitem na jeden tytuł
wykonawczy. Do tego dochodzi opłata manipulacyjna za wszczęcie egzekucji administracyjnej. Stawki i limity
są w rejestrze reguł. Wynik to szacunek dla jednego tytułu wykonawczego: program nie zna zaokrąglenia
opłat w całym akcie, więc karta podaje go jako szacunek.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import rejestr_regul

_GROSZ = Decimal("0.01")


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def koszty_egzekucji(
    naleznosc: Decimal,
    odsetki: Decimal,
    upomnienie: Decimal,
    *,
    dobrowolnie: bool,
    na_dzien: date,
) -> Decimal:
    """Opłata manipulacyjna plus opłata egzekucyjna w złotych, do grosza.

    Opłata egzekucyjna to 5 % (zapłata po wszczęciu egzekucji) albo 10 % (egzekucja przymusowa) sumy
    należności, odsetek i kosztów upomnienia, najwyżej do limitu na jeden tytuł wykonawczy."""
    if naleznosc < 0 or odsetki < 0 or upomnienie < 0:
        raise NieprawidloweDaneError(
            "Należność, odsetki i koszty upomnienia nie mogą być ujemne.", kod="egzekucja.ujemna_kwota"
        )
    if naleznosc == 0 and odsetki == 0 and upomnienie == 0:
        # Nic do wyegzekwowania: zobowiązanie wygasło albo zostało zapłacone przed wszczęciem egzekucji (art. 64 § 3
        # pkt 1 UPEA), więc żadna opłata nie powstaje.
        return Decimal("0")
    suma = naleznosc + odsetki + upomnienie
    manipulacyjna = rejestr_regul.wartosc(rejestr_regul.EGZEKUCJA_OPLATA_MANIPULACYJNA, na_dzien)
    if dobrowolnie:
        ulamek = rejestr_regul.wartosc(rejestr_regul.EGZEKUCJA_OPLATA_DOBROWOLNA, na_dzien)
        limit = rejestr_regul.wartosc(rejestr_regul.EGZEKUCJA_OPLATA_DOBROWOLNA_MAKS, na_dzien)
    else:
        ulamek = rejestr_regul.wartosc(rejestr_regul.EGZEKUCJA_OPLATA_PRZYMUSOWA, na_dzien)
        limit = rejestr_regul.wartosc(rejestr_regul.EGZEKUCJA_OPLATA_PRZYMUSOWA_MAKS, na_dzien)
    egzekucyjna = min(_grosz(suma * ulamek), limit)
    return _grosz(manipulacyjna + egzekucyjna)
