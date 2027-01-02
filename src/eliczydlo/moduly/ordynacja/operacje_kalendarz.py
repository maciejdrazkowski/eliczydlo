"""Operacja kalendarza ICS: odczyt pliku z terminami. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja.usluga_kalendarz import PobierzKalendarz, kalendarz
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikPlik
from eliczydlo.silnik.pliki import Plik

# Kalendarz z rokiem terminów, z zapasem ponad najgęstszy zestaw obowiązków.
LIMIT_KALENDARZA_BAJTOW = 2_000_000

type OperacjaKalendarza = Operacja[PobierzKalendarz, Plik, Never, Never]

OPERACJE: tuple[OperacjaKalendarza, ...] = (
    Operacja(
        klucz="ordynacja.kalendarz_ics",
        nazwa="Kalendarz terminów",
        opis="Plik ICS z terminami za okres, do kalendarza w telefonie albo komputerze.",
        skutek=Skutek.ODCZYT,
        polecenie=PobierzKalendarz,
        wykonaj=kalendarz,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Od dnia"),
            PoleWejscia(nazwa="do", etykieta="Do dnia"),
            PoleWejscia(nazwa="mimo_brakow", etykieta="Pobierz mimo braków"),
        ),
        wynik=WynikPlik(limit_bajtow=LIMIT_KALENDARZA_BAJTOW),
        ekran="/terminy",
    ),
)
