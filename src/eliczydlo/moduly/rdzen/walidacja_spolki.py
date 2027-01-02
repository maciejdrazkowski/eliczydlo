"""Sprawdzenia danych podmiotu, które dzielą kolejne kroki: kwota z groszami i dzień, który już nastąpił."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

_GROSZ = Decimal("0.01")


def wymagaj_kwoty(kwota: Decimal, pole: str) -> None:
    # Kwota ujemna i kwota bez pełnych groszy to błąd wpisu. Zero jest dozwolone.
    if kwota < 0 or kwota != kwota.quantize(_GROSZ):
        raise Odmowa(
            kod="rdzen.kwota_bledna",
            komunikat="Kwota nie może być ujemna i ma mieć pełne grosze.",
            co_dalej="Popraw kwotę.",
            pole=pole,
        )


def wymagaj_dnia(k: Kontekst, dzien: date, pole: str) -> None:
    # Zdarzenie, które już zaszło, nie może mieć dnia po dzisiejszym. Dzisiaj bierze się z zegara programu.
    if dzien > k.zegar.dzis():
        raise Odmowa(
            kod="rdzen.dzien_z_przyszlosci",
            komunikat="Ta data jeszcze nie nastąpiła.",
            co_dalej="Popraw datę.",
            pole=pole,
        )
