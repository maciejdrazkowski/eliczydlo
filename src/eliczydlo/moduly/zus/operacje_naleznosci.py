"""Operacje należności ZUS: podgląd przedawnienia składek i zwrotu. Nic nie zapisują, liczą tylko przepisy."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.zus import usluga_naleznosci as usluga
from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu, RodzajNaleznosci
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_RODZAJU = (
    (RodzajNaleznosci.SKLADKI, "Składki, od dnia po terminie płatności"),
    (RodzajNaleznosci.DECYZJA_OSOBY_TRZECIEJ, "Decyzja o odpowiedzialności osoby trzeciej albo następcy prawnego"),
)


def _zdanie_przedawnienia(w: Obliczenie) -> str:
    if any(ustalenie.klucz == "nie_przedawnia_sie" for ustalenie in w.ustalenia):
        return "Należność zabezpieczona hipoteką albo zastawem nie przedawnia się. Po terminie egzekucja tylko z przedmiotu."
    koniec = w.ustalenie("koniec").wartosc
    if w.ustalenie("przedawnione").wartosc is True:
        return f"Należność przedawniła się. Ostatni dzień przed przedawnieniem był {koniec:%d.%m.%Y}."
    return f"Należność nie przedawniła się. Ostatni dzień przed przedawnieniem: {koniec:%d.%m.%Y}."


def _zdanie_zwrotu(w: Obliczenie) -> str:
    koniec = w.ustalenie("koniec").wartosc
    zdanie = f"Prawo do zwrotu trwa do {koniec:%d.%m.%Y}."
    if any(ustalenie.klucz == "kolejnosc_zaliczenia" for ustalenie in w.ustalenia):
        kolejnosc = w.ustalenie("kolejnosc_zaliczenia").wartosc
        zdanie += f" Kolejność zaliczenia: {kolejnosc}."
    if any(ustalenie.klucz == "oprocentowanie_od" for ustalenie in w.ustalenia):
        oprocentowanie = w.ustalenie("oprocentowanie_od").wartosc
        zdanie += f" Oprocentowanie od {oprocentowanie:%d.%m.%Y}."
    return zdanie


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R i P zostają Never.
type OperacjaNaleznosci = (
    Operacja[DanePrzedawnienia, Obliczenie, Never, Never] | Operacja[DaneZwrotu, Obliczenie, Never, Never]
)

OPERACJE: tuple[OperacjaNaleznosci, ...] = (
    Operacja(
        klucz="zus.przedawnienie_pokaz",
        nazwa="Przedawnienie składek",
        opis="Ostatni dzień przed przedawnieniem składek albo decyzji osoby trzeciej, z zawieszeniami. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DanePrzedawnienia,
        wykonaj=usluga.przedawnienie_skladek,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj należności", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="dzien_odniesienia", etykieta="Termin płatności albo dzień decyzji"),
            PoleWejscia(nazwa="na_dzien", etykieta="Dzień, na który sprawdzić przedawnienie"),
            PoleWejscia(
                nazwa="zawieszenia",
                etykieta="Okresy zawieszenia biegu",
                podpowiedz="Dni, w których bieg przedawnienia się zawiesił. Nakładających się okresów nie łączy się po cichu.",
                pozycje=(
                    PoleWejscia(nazwa="od", etykieta="Pierwszy dzień zawieszenia"),
                    PoleWejscia(nazwa="do", etykieta="Ostatni dzień zawieszenia"),
                ),
            ),
            PoleWejscia(
                nazwa="bieg_na_nowo",
                etykieta="Dzień, od którego bieg zaczął się na nowo po przerwaniu",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zabezpieczona", etykieta="Zabezpieczona hipoteką albo zastawem"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_przedawnienia),
    ),
    Operacja(
        klucz="zus.zwrot_pokaz",
        nazwa="Zwrot składek",
        opis="Przedawnienie prawa do zwrotu, termin zwrotu i oprocentowanie nienależnie opłaconych składek. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneZwrotu,
        wykonaj=usluga.zwrot_skladek,
        pola=(
            PoleWejscia(nazwa="oplacono", etykieta="Dzień opłacenia składek"),
            PoleWejscia(
                nazwa="zawiadomiono",
                etykieta="Dzień zawiadomienia o nienależnie opłaconych składkach",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="wniosek", etykieta="Dzień wniosku o zwrot", nieobowiazkowe=True),
            PoleWejscia(nazwa="zwrocono", etykieta="Dzień zwrotu składek", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="zawieszenia",
                etykieta="Okresy zawieszenia biegu",
                pozycje=(
                    PoleWejscia(nazwa="od", etykieta="Pierwszy dzień zawieszenia"),
                    PoleWejscia(nazwa="do", etykieta="Ostatni dzień zawieszenia"),
                ),
            ),
            PoleWejscia(nazwa="na_dzien", etykieta="Dzień, na który sprawdzić zwrot"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zwrotu),
    ),
)
