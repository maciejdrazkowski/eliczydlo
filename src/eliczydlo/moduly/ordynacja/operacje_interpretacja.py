"""Operacje interpretacji indywidualnej: lista wniosków i zapisy dodania, uzupełnienia, zamknięcia i wycofania. Bez reguł i SQL."""

from __future__ import annotations

from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_interpretacja as usluga
from eliczydlo.moduly.ordynacja.dane_interpretacja import (
    DodajInterpretacje,
    ListaInterpretacji,
    PokazInterpretacje,
    Rozliczenie,
    StanInterpretacji,
    UzupelnijInterpretacje,
    WycofajInterpretacje,
    ZamkniecieWniosku,
    ZamknijInterpretacje,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista

_NAZWY_ROZLICZENIA: tuple[tuple[Enum, str], ...] = (
    (Rozliczenie.ROCZNE, "roczne"),
    (Rozliczenie.KWARTALNE, "kwartalne"),
    (Rozliczenie.MIESIECZNE, "miesięczne"),
)
_NAZWY_ZAMKNIECIA: tuple[tuple[Enum, str], ...] = (
    (ZamkniecieWniosku.BEZ_ROZPATRZENIA, "Bez rozpatrzenia"),
    (ZamkniecieWniosku.ODMOWA_WSZCZECIA, "Odmowa wszczęcia"),
    (ZamkniecieWniosku.WYCOFANY, "Wycofany"),
    (ZamkniecieWniosku.PRZYJETA_MILCZACA, "Przyjęta milcząca"),
)

_KOLUMNY: tuple[KolumnaWyniku[StanInterpretacji], ...] = (
    KolumnaWyniku(nazwa="znak", naglowek="Znak"),
    KolumnaWyniku(nazwa="oplata", naglowek="Opłata"),
    KolumnaWyniku(nazwa="wydac_do", naglowek="Wydać do"),
    KolumnaWyniku(nazwa="milczaca_od", naglowek="Milcząca od"),
    KolumnaWyniku(nazwa="chroni_do", naglowek="Chroni do"),
    KolumnaWyniku(nazwa="opis", naglowek="Stan"),
)
_PANEL: tuple[KolumnaWyniku[StanInterpretacji], ...] = (KolumnaWyniku(nazwa="zakres", naglowek="Zakres"),)


def _zdanie(s: StanInterpretacji) -> str:
    return f"Wniosek {s.znak}. {s.opis}"


type OperacjaInterpretacji = (
    Operacja[PokazInterpretacje, ListaInterpretacji, StanInterpretacji, Never]
    | Operacja[DodajInterpretacje, StanInterpretacji, Never, Never]
    | Operacja[UzupelnijInterpretacje, StanInterpretacji, Never, Never]
    | Operacja[ZamknijInterpretacje, StanInterpretacji, Never, Never]
    | Operacja[WycofajInterpretacje, StanInterpretacji, Never, Never]
)

OPERACJE_INTERPRETACJI: tuple[OperacjaInterpretacji, ...] = (
    Operacja(
        klucz="ordynacja.interpretacje",
        nazwa="Wnioski o interpretację",
        opis="Pokazuje wnioski o interpretację z terminem wydania, okresem milczenia i ochroną.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazInterpretacje,
        wykonaj=usluga.lista_interpretacji,
        pola=(),
        wynik=WynikLista(
            kolumny=_KOLUMNY,
            pusto="Nie ma wniosków o interpretację.",
            dodaj="ordynacja.interpretacja_dodaj",
            panel=_PANEL,
        ),
    ),
    Operacja(
        klucz="ordynacja.interpretacja_dodaj",
        nazwa="Dodaj wniosek o interpretację",
        opis="Zapisuje wniosek o interpretację i liczy opłatę, termin wydania i okres ochrony.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajInterpretacje,
        wykonaj=usluga.dodaj_interpretacje,
        pola=(
            PoleWejscia(nazwa="znak", etykieta="Znak sprawy"),
            PoleWejscia(nazwa="zakres", etykieta="Zakres wniosku"),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia wniosku"),
            PoleWejscia(
                nazwa="otrzymano",
                etykieta="Dzień otrzymania przez organ",
                podpowiedz="Zostaw puste, gdy organ otrzymał wniosek w dniu złożenia.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="stany_faktyczne", etykieta="Liczba stanów faktycznych we wniosku"),
            PoleWejscia(nazwa="dni_wylaczone", etykieta="Dni wyłączone z terminu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofaj wniosek z podaniem powodu.",
    ),
    Operacja(
        klucz="ordynacja.interpretacja_uzupelnij",
        nazwa="Uzupełnij wniosek o interpretację",
        opis=(
            "Wpisuje daty wydania, doręczenia i zmiany interpretacji oraz dni wyłączone z terminu. "
            "Puste pole nie kasuje zapisanej daty."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijInterpretacje,
        wykonaj=usluga.uzupelnij_interpretacje,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Wniosek"),
            PoleWejscia(nazwa="dni_wylaczone", etykieta="Dni wyłączone z terminu"),
            PoleWejscia(nazwa="otrzymano", etykieta="Dzień otrzymania przez organ", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="wydano",
                etykieta="Dzień wydania interpretacji",
                podpowiedz="Wymagany, gdy wpisujesz dzień doręczenia.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="doreczono", etykieta="Dzień doręczenia interpretacji", nieobowiazkowe=True),
            PoleWejscia(nazwa="zmieniono", etykieta="Dzień doręczenia zmienionej interpretacji", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="rozliczenie",
                etykieta="Rozliczenie podatków",
                nazwy=_NAZWY_ROZLICZENIA,
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="ordynacja.interpretacja_zamknij",
        nazwa="Zamknij wniosek o interpretację",
        opis="Zamyka wniosek bez wydania interpretacji, z podaniem sposobu zamknięcia i dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZamknijInterpretacje,
        wykonaj=usluga.zamknij_interpretacje,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Wniosek"),
            PoleWejscia(nazwa="zamkniecie", etykieta="Sposób zamknięcia", nazwy=_NAZWY_ZAMKNIECIA),
            PoleWejscia(nazwa="dzien", etykieta="Dzień zamknięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
    Operacja(
        klucz="ordynacja.interpretacja_wycofaj",
        nazwa="Wycofaj wniosek o interpretację",
        opis="Wycofuje wniosek o interpretację z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajInterpretacje,
        wykonaj=usluga.wycofaj_interpretacje,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Wniosek"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
    ),
)
