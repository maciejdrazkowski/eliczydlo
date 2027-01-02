"""Operacja listy wysyłek: próby z wynikiem i próby bez wyniku.

Zapis wysyłek nie ma operacji w menu, bo wołają go moduły wysyłające, a nie człowiek.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_wysylki
from eliczydlo.moduly.rdzen.dane_wysylki import ListaWysylek, PokazWysylki, Wysylka
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikLista

type OperacjaWysylki = Operacja[PokazWysylki, ListaWysylek, Wysylka, Never]

OPERACJE_WYSYLKI: tuple[OperacjaWysylki, ...] = (
    Operacja(
        klucz="rdzen.wysylki",
        nazwa="Wysyłki",
        opis="Próby wysyłek z wynikiem i bez. Próba bez wyniku to wysyłka, której wynik nie dotarł.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazWysylki,
        wykonaj=usluga_wysylki.lista_wysylek,
        pola=(PoleWejscia("tylko_otwarte", "Tylko bez wyniku"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("rodzaj", "Rodzaj"),
                KolumnaWyniku("kanal", "Kanał"),
                KolumnaWyniku("rozpoczeto", "Rozpoczęto"),
                KolumnaWyniku("wynik", "Wynik"),
            ),
            pusto="Nie ma jeszcze wysyłek.",
        ),
        menu=Menu("Firma", 90),
    ),
)
