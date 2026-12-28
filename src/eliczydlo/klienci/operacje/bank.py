"""Operacje w Banku: rozstrzygnięcie pozycji wyciągu i decyzje o propozycjach."""

from __future__ import annotations

from eliczydlo.klienci.operacje.model import OpisOperacji

OPERACJE: tuple[OpisOperacji, ...] = (
    OpisOperacji(
        klucz="bank rozstrzygnij",
        nazwa="Rozstrzygnij pozycję banku",
        podglad=None,
        zapis="zatwierdz_dopasowanie",
        odwracalnosc="Przypisanie cofniesz w Banku: Cofnij przypisanie. Decyzję o braku dopasowania cofniesz tam przyciskiem Cofnij „brak dopasowania”.",
        podstawa="Decyzja użytkownika",
        etykiety=(),
        pochodzenie=(),
    ),
    OpisOperacji(
        klucz="bank propozycje zatwierdz",
        nazwa="Zatwierdź propozycję bankową",
        podglad=None,
        zapis="zatwierdz_propozycje_bankowa",
        odwracalnosc="Cofniesz to w Banku: Cofnij decyzję. Nie cofniesz wpłaty z wpisem w kolumnie 15 KPiR, ujętej w złożonym zeznaniu albo z dołączonym potwierdzeniem.",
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
