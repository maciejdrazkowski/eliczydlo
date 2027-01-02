"""Dane składek społecznych wypłaty: wejście reguły i składki już policzone w miesiącu."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.place.dane import Objecie


@dataclass(frozen=True, slots=True)
class SkladkiMiesiaca:
    # Składki jednej wypłaty (albo suma wcześniejszych wypłat tego samego miesiąca, gdy to wejście reguły).
    podstawa_er: Decimal
    podstawa_chorobowa: Decimal
    podstawa_wypadkowa: Decimal
    emerytalna_ubezpieczony: Decimal
    emerytalna_platnik: Decimal
    rentowa_ubezpieczony: Decimal
    rentowa_platnik: Decimal
    chorobowa: Decimal
    wypadkowa: Decimal
    fep: Decimal


@dataclass(frozen=True, slots=True)
class DaneSkladek:
    podstawa: Decimal  # przychód wypłaty bez wynagrodzenia chorobowego i zasiłków
    podstawa_er_w_roku: Decimal  # podstawa z poprzednich list i z wcześniejszych wypłat tej listy
    podstawa_er_inni_platnicy: Decimal | None  # None, gdy osoba nie zawiadomiła o innych płatnikach
    emerytalne_rentowe: Objecie
    chorobowe: Objecie
    wypadkowe: bool
    fep: bool
    stopa_wypadkowa: Decimal | None  # ułamek, np. 0.0167; None tylko bez ubezpieczenia wypadkowego
    # Suma składek wcześniejszych wypłat tego samego miesiąca; zera, gdy to pierwsza wypłata.
    wczesniej: SkladkiMiesiaca

    def __post_init__(self) -> None:
        # Bez stopy nie ma składki wypadkowej, a brak stopy przy tym ubezpieczeniu to błąd wołającego.
        if self.wypadkowe and self.stopa_wypadkowa is None:
            raise ValueError("Składka wypadkowa wymaga stopy płatnika.")
