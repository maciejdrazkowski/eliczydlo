"""Operacja wydruku ksiąg: jedna deklaracja daje polecenie, trasę i plik do pobrania.

Żadnych reguł ani SQL. Wydruk nic nie zapisuje.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_wydruk import PostacWydruku, RodzajKsiegi, WydrukKsiegi
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikPlik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik

_NAZWY_RODZAJU = (
    (RodzajKsiegi.DZIENNIK, "Dziennik"),
    (RodzajKsiegi.KSIEGA_GLOWNA, "Księga główna"),
    (RodzajKsiegi.ZESTAWIENIE, "Zestawienie obrotów i sald"),
    (RodzajKsiegi.SALDA_POMOCNICZE, "Salda ksiąg pomocniczych"),
)

_NAZWY_POSTACI = (
    (PostacWydruku.HTML, "HTML"),
    (PostacWydruku.CSV, "CSV"),
)


def _miesiac_dzis(k: Kontekst) -> str:
    return f"{k.zegar.dzis():%Y-%m}"


_OKRES = PoleWejscia(nazwa="okres", etykieta="Miesiąc albo rok", podstaw=_miesiac_dzis)

OPERACJE: tuple[Operacja[WydrukKsiegi, Plik, Never, Never], ...] = (
    Operacja(
        klucz="ksiegi.wydruk",
        nazwa="Wydruk ksiąg",
        opis="Dziennik, księga główna, zestawienie albo salda pomocnicze za miesiąc albo rok, w HTML albo CSV",
        skutek=Skutek.ODCZYT,
        polecenie=WydrukKsiegi,
        wykonaj=usluga.wydruk_ksiegi,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Która księga", nazwy=_NAZWY_RODZAJU),
            _OKRES,
            PoleWejscia(nazwa="postac", etykieta="Postać pliku", nazwy=_NAZWY_POSTACI),
        ),
        wynik=WynikPlik(limit_bajtow=50_000_000),
        menu=Menu("Księgi", 80),
    ),
)
