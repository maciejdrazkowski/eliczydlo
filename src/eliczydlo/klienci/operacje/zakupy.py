"""Operacje na zakupach: księgowanie faktury zakupu i pominięcie faktury z KSeF."""

from __future__ import annotations

from eliczydlo.klienci.operacje.model import OpisOperacji

OPERACJE: tuple[OpisOperacji, ...] = (
    OpisOperacji(
        klucz="kpir zaksieguj zakup",
        nazwa="Zaksięguj zakup",
        podglad=None,
        zapis="zaksieguj_fakture_zakupu",
        odwracalnosc="Dziś program nie ma cofnięcia zakupu.",
        podstawa="art. 22 ust. 6b ustawy o PIT; art. 86 ustawy o VAT",
        etykiety=(
            ("faktura_id", "Faktura zakupu (id)"),
            ("miesiac", "Miesiąc KPiR (RRRR-MM)"),
            ("kolumna", "Kolumna KPiR (12-15)"),
            ("odliczenie", "Prawo do odliczenia VAT"),
        ),
        pochodzenie=(),
    ),
    OpisOperacji(
        klucz="ksef pomin",
        nazwa="Nie księguj faktury",
        podglad=None,
        zapis="pomin_fakture_zakupu",
        odwracalnosc="Cofniesz to przyciskiem „Jednak księguję” przy fakturze albo poleceniem ksef cofnij-pominiecie.",
        podstawa="Decyzja użytkownika",
        etykiety=(),
        pochodzenie=(),
    ),
)
