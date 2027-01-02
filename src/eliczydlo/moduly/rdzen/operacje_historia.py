"""Operacja historii zdarzeń: lista z menu Ustawienia, bez pól wymaganych, więc otwarcie pokazuje listę."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_historia
from eliczydlo.moduly.rdzen.dane_historia import (
    PokazHistorie,
    StatusHistorii,
    StronaHistorii,
    WpisHistorii,
    WynikZdarzenia,
    ZakresHistorii,
)
from eliczydlo.moduly.rdzen.nazwy_historii import encje_do_wyboru, nazwa_wejscia, operacje_do_wyboru
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikLista
from eliczydlo.silnik.kontekst import Wejscie

# Bez jawnego typu mypy nie wnioskuje typu operacji, której P zostaje Never.
type OperacjaHistorii = Operacja[PokazHistorie, StronaHistorii, WpisHistorii, Never]

_NAZWY_ZAKRESU = (
    (ZakresHistorii.OD_MIESIACA, "Od miesiąca"),
    (ZakresHistorii.TEN_MIESIAC, "Tylko ten miesiąc"),
    (ZakresHistorii.CALA_HISTORIA, "Cała historia"),
)
_NAZWY_STATUSU = (
    (StatusHistorii.UDANE, "Udane"),
    (StatusHistorii.NIEUDANE, "Nieudane"),
    (StatusHistorii.DO_SPRAWDZENIA, "Do sprawdzenia"),
)
_NAZWY_WYNIKU = (
    (WynikZdarzenia.UDANE, "Udane"),
    (WynikZdarzenia.NIEUDANE, "Nieudane"),
    (WynikZdarzenia.DO_SPRAWDZENIA, "Do sprawdzenia"),
)

OPERACJE_HISTORII: tuple[OperacjaHistorii, ...] = (
    Operacja(
        klucz="rdzen.historia",
        nazwa="Historia zdarzeń",
        opis="Zdarzenia firmy od najnowszego: zmiany, odmowy i kroki, których wynik program jeszcze nie zna.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazHistorie,
        wykonaj=usluga_historia.historia,
        pola=(
            PoleWejscia("miesiac", "Miesiąc", "Puste: lista bez granicy miesiąca.", nieobowiazkowe=True),
            PoleWejscia("zakres", "Zakres", nazwy=_NAZWY_ZAKRESU, nieobowiazkowe=True),
            PoleWejscia("status", "Wynik", nazwy=_NAZWY_STATUSU, nieobowiazkowe=True),
            PoleWejscia(
                "operacja",
                "Operacja",
                nieobowiazkowe=True,
                wybory=lambda _k, _d: operacje_do_wyboru(),
            ),
            PoleWejscia(
                "encja",
                "Rodzaj danych",
                nieobowiazkowe=True,
                wybory=lambda _k, _d: encje_do_wyboru(),
            ),
            PoleWejscia(
                "wejscie",
                "Wejście",
                nieobowiazkowe=True,
                wybory=lambda _k, _d: tuple((wejscie.value, nazwa_wejscia(wejscie.value)) for wejscie in Wejscie),
            ),
            PoleWejscia("strona", "Strona", nieobowiazkowe=True),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("czas", "Czas"),
                KolumnaWyniku("zdanie", "Zdarzenie"),
                KolumnaWyniku("wynik", "Wynik", nazwy=_NAZWY_WYNIKU, adres=lambda wpis: wpis.adres),
                KolumnaWyniku("wejscie", "Wejście"),
                KolumnaWyniku("osoba", "Osoba"),
            ),
            pusto="Nie ma zdarzeń do pokazania.",
            panel=(
                KolumnaWyniku("opis_zmian", "Zmiany"),
                KolumnaWyniku("powod", "Powód"),
                KolumnaWyniku("odmowa", "Odmowa"),
                KolumnaWyniku("id_polecenia", "Identyfikator polecenia"),
                KolumnaWyniku("przed", "Przed", drugorzedna=True),
                KolumnaWyniku("po", "Po", drugorzedna=True),
            ),
        ),
        menu=Menu("Ustawienia", 50),
    ),
)
