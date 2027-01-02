"""Operacja sprawdzenia terminu przy piśmie: formularz i karta wyniku, bez zapisu i bez reguł."""

from __future__ import annotations

from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma, DrogaPisma
from eliczydlo.moduly.ordynacja.usluga_pismo_termin import zachowanie_terminu
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_DROGI: tuple[tuple[Enum, str], ...] = (
    (DrogaPisma.E_DORECZENIA, "e-Doręczenia"),
    (DrogaPisma.POCZTA_POLSKA, "Poczta Polska"),
    (DrogaPisma.POCZTA_UE, "Poczta z kraju Unii Europejskiej"),
    (DrogaPisma.POCZTA_POZA_UE, "Poczta spoza Unii Europejskiej"),
    (DrogaPisma.KONSULAT, "Polski urząd konsularny"),
    (DrogaPisma.URZAD, "Urząd"),
    (DrogaPisma.KURIER, "Kurier"),
)


def _zdanie(w: Obliczenie) -> str:
    if w.ustalenie("zachowany").wartosc is True:
        return "Termin zachowany."
    return "Termin nie został zachowany."


OPERACJE_PISMO_TERMIN: tuple[Operacja[DanePisma, Obliczenie, Never, Never], ...] = (
    Operacja(
        klucz="ordynacja.termin_zachowany",
        nazwa="Termin zachowany przy piśmie",
        opis="Sprawdza, czy pismo do organu zdążyło przed terminem, według dnia nadania albo dotarcia.",
        skutek=Skutek.ODCZYT,
        polecenie=DanePisma,
        wykonaj=zachowanie_terminu,
        pola=(
            PoleWejscia(nazwa="droga", etykieta="Droga pisma", nazwy=_NAZWY_DROGI),
            PoleWejscia(nazwa="termin", etykieta="Ostatni dzień terminu"),
            PoleWejscia(
                nazwa="wyslano",
                etykieta="Dzień nadania, wysłania albo złożenia",
                podpowiedz="Dla e-Doręczeń dzień wysłania, dla konsulatu dzień złożenia.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dowod_otrzymania",
                etykieta="Czy system wydał dowód otrzymania",
                podpowiedz="Tylko dla e-Doręczeń.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="dotarlo",
                etykieta="Dzień dotarcia do placówki albo urzędu",
                podpowiedz="Dla poczty spoza UE, urzędu i kuriera.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        menu=Menu(grupa="Rozrachunki", kolejnosc=70),
    ),
)
