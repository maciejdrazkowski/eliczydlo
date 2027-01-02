"""Numer rachunku: zapis do porównania i sprawdzenie wzoru IBAN z sumą kontrolną MOD 97."""

from __future__ import annotations

import re

from eliczydlo.silnik.odmowa import Odmowa

# Spacje, łączniki i kropki wpisują ludzie i banki dla czytelności, a porównanie ich nie potrzebuje.
_SEPARATORY = re.compile(r"[\s.\-]")
# Polski numer to 26 cyfr, a jego IBAN to prefiks PL i te same cyfry.
_POLSKI = re.compile(r"[0-9]{26}")
_ZAGRANICZNY = re.compile(r"[A-Z]{2}[0-9]{2}[0-9A-Z]{10,30}")


def znormalizuj(numer: str) -> str:
    # Bez kodu PL ten sam polski rachunek ma jeden zapis, niezależnie od tego, czy użytkownik go wpisał.
    return _SEPARATORY.sub("", numer).upper().removeprefix("PL")


def sprawdz_numer(numer: str) -> str:
    """Zwraca numer znormalizowany, gdy ma wzór IBAN i zgodną sumę MOD 97. W przeciwnym razie odmawia."""
    normalny = znormalizuj(numer)
    if _POLSKI.fullmatch(normalny):
        iban = f"PL{normalny}"
    elif _ZAGRANICZNY.fullmatch(normalny):
        iban = normalny
    else:
        raise _zly_numer()
    if _reszta_mod_97(iban) != 1:
        raise _zly_numer()
    return normalny


def _reszta_mod_97(iban: str) -> int:
    # Cztery pierwsze znaki przenosimy na koniec, a litery zamieniamy na liczby od 10 do 35.
    przestawiony = iban[4:] + iban[:4]
    cyfry = "".join(str(int(znak, 36)) for znak in przestawiony)
    return int(cyfry) % 97


def _zly_numer() -> Odmowa:
    return Odmowa(
        "bank.zly_numer",
        "Numer rachunku jest niepoprawny.",
        "Przepisz go jeszcze raz z umowy albo z banku.",
    )
