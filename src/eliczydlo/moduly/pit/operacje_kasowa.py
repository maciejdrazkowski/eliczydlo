"""Operacje metody kasowej PIT: odczyt stosowania metody w roku i zapis wyboru z przychodem za rok poprzedni."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_kasowa
from eliczydlo.moduly.pit.dane_kasowa import OdczytMetodyKasowej, WynikMetodyKasowej, ZapiszMetodeKasowa
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta


def _zdanie(w: WynikMetodyKasowej) -> str:
    if w.stosuje:
        return f"Metoda kasowa obowiązuje w roku {w.rok}."
    return f"Metoda kasowa nie obowiązuje w roku {w.rok}."


def _dzien_zapisu(p: ZapiszMetodeKasowa) -> date:
    # Program liczy wybór od dnia rozpoczęcia w roku rozpoczęcia. Operacja sprawdza firmę na koniec roku, kiedy firma już istnieje.
    return date(p.rok, 12, 31)


OPERACJE_KASOWEJ: tuple[
    Operacja[OdczytMetodyKasowej, WynikMetodyKasowej, Never, Never]
    | Operacja[ZapiszMetodeKasowa, WynikMetodyKasowej, Never, Never],
    ...,
] = (
    Operacja(
        klucz="pit.metoda_kasowa",
        nazwa="Czy stosuje się metodę kasową",
        opis="Sprawdza, czy w roku przychody rozlicza się metodą kasową. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=OdczytMetodyKasowej,
        wykonaj=usluga_kasowa.odczyt_metody,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="pit.metoda_kasowa_zapisz",
        nazwa="Wybór metody kasowej",
        opis="Zapisuje oświadczenie o metodzie kasowej na rok i przychód za rok poprzedni. Sprawdza termin i limit",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszMetodeKasowa,
        wykonaj=usluga_kasowa.zapisz_metode_kasowa,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(
                nazwa="stosuje",
                etykieta="Stosuję metodę kasową w tym roku",
                podpowiedz="Nie zaznaczaj, jeśli metody nie stosujesz albo z niej rezygnujesz.",
            ),
            PoleWejscia(
                nazwa="data_pisma",
                etykieta="Data złożenia oświadczenia albo rezygnacji",
                podpowiedz="Przy wyborze i przy rezygnacji program sprawdza, czy pismo jest w terminie.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="przychod_poprzedni",
                etykieta="Przychód za poprzedni rok z działalności prowadzonej samodzielnie",
                podpowiedz=(
                    "Obejmuje wszystkie działalności prowadzone samodzielnie. "
                    "Udziałów w spółkach nie wlicza się."
                ),
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij oświadczenie na liście oświadczeń i zapisz nowe.",
        dzien=_dzien_zapisu,
        dostepnosc=usluga_kasowa.dostepnosc,
    ),
)
