"""Operacje w Banku: rozstrzygnięcie pozycji wyciągu i decyzje o propozycjach."""

from __future__ import annotations

from eliczydlo.klienci.operacje.model import OpisOperacji

OPERACJE: tuple[OpisOperacji, ...] = (
    OpisOperacji(
        klucz="bank rozstrzygnij",
        nazwa="Rozstrzygnij pozycję banku",
        podglad=None,
        zapis="zatwierdz_dopasowanie",
        odwracalnosc="Cofniesz to w Banku: Cofnij przypisanie.",
        podstawa="Decyzja użytkownika",
        etykiety=(),
        pochodzenie=(),
    ),
    OpisOperacji(
        klucz="bank propozycje zatwierdz",
        nazwa="Zatwierdź propozycję bankową",
        podglad=None,
        zapis="zatwierdz_propozycje_bankowa",
        odwracalnosc="Cofniesz to w Banku: Cofnij decyzję.",
        podstawa="Decyzja użytkownika",
        etykiety=(),
        pochodzenie=(),
    ),
    OpisOperacji(
        klucz="bank propozycje odrzuc",
        nazwa="Odrzuć propozycję bankową",
        podglad=None,
        zapis="odrzuc_propozycje_bankowa",
        odwracalnosc="Cofniesz to w Banku: Cofnij decyzję.",
        podstawa="Decyzja użytkownika",
        etykiety=(),
        pochodzenie=(),
    ),
)
