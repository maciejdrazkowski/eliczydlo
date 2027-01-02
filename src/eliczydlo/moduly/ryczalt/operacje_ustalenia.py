"""Operacje ustaleń ryczałtu: lista ustaleń podatnika, zapisy najmu, punktu 4 i sposobu wpłat oraz cofnięcie wpisu.

Bez reguł, SQL i sieci; liczy to usługa.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ryczalt import usluga, usluga_ustalenia
from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ustalenia import (
    CofnijUstalenie,
    KolejnoscDnia,
    ListaUstalen,
    PokazUstalenia,
    PotwierdzPunkt4Poza,
    RozliczenieNajmu,
    SposobWplat,
    TabelaUstalen,
    WynikUstalenia,
    ZapiszPunkt4Poza,
    ZapiszRozliczenieNajmu,
    ZapiszSposobWplat,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_ZRODLA = (
    (ZrodloPrzychodu.DZIALALNOSC, "Działalność"),
    (ZrodloPrzychodu.NAJEM_PRYWATNY, "Najem prywatny"),
)
_NAZWY_SPOSOBU_NAJMU = (
    (RozliczenieNajmu.TYLKO_PODATNIK, "Tylko podatnik"),
    (RozliczenieNajmu.WEDLUG_UDZIALU, "Według udziału"),
    (RozliczenieNajmu.CALOSC_PODATNIK, "Całość podatnik"),
    (RozliczenieNajmu.CALOSC_MALZONEK, "Całość małżonek"),
)
_NAZWY_KOLEJNOSCI = (
    (KolejnoscDnia.PRZED, "Przed wpisami firmy tego dnia"),
    (KolejnoscDnia.PO, "Po wpisach firmy tego dnia"),
)
_NAZWY_SPOSOBU_WPLAT = (
    (SposobWplat.MIESIECZNE, "Miesięczne"),
    (SposobWplat.KWARTALNE, "Kwartalne"),
)
_NAZWY_TABELI = (
    (TabelaUstalen.OSWIADCZENIE, "Oświadczenie"),
    (TabelaUstalen.KWOTA, "Kwota"),
)

type OperacjaUstalen = (
    Operacja[PokazUstalenia, ListaUstalen, Never, Never]
    | Operacja[ZapiszRozliczenieNajmu, WynikUstalenia, Never, Never]
    | Operacja[ZapiszPunkt4Poza, WynikUstalenia, Never, Never]
    | Operacja[PotwierdzPunkt4Poza, WynikUstalenia, Never, Never]
    | Operacja[ZapiszSposobWplat, WynikUstalenia, Never, Never]
    | Operacja[CofnijUstalenie, WynikUstalenia, Never, Never]
)

OPERACJE_USTALENIA: tuple[OperacjaUstalen, ...] = (
    Operacja(
        klucz="ryczalt.ustalenia",
        dostepnosc=usluga.dostepnosc_ewidencji,
        nazwa="Ustalenia ryczałtu",
        opis="Rozliczenia najmu, odpowiedzi i kwoty punktu 4 spoza firmy oraz sposób wpłat za rok.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazUstalenia,
        wykonaj=usluga_ustalenia.ustalenia,
        pola=(
            PoleWejscia("rok", "Rok podatkowy"),
            PoleWejscia(
                "wspolnik_id",
                "Wspólnik, tylko w spółce cywilnej",
                podpowiedz="Bez wskazania lista dotyczy firmy.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("rodzaj", "Rodzaj"),
                KolumnaWyniku("od", "Od"),
                KolumnaWyniku("do", "Do"),
                KolumnaWyniku("tresc", "Treść"),
                KolumnaWyniku("kwota", "Kwota"),
            ),
            pusto="Nie ma jeszcze ustaleń na ten rok.",
            czynnosci=(
                CzynnoscWiersza(
                    "ryczalt.ustalenie_cofnij",
                    (("tabela", "tabela"), ("wiersz_id", "id")),
                    lambda _wiersz: "",
                ),
            ),
        ),
        menu=Menu("Ryczałt", 30),
        dzien=lambda p: date(p.rok, 12, 31),
    ),
    Operacja(
        klucz="ryczalt.najem_rozliczenie",
        dzien=lambda p: p.od,
        dostepnosc=usluga.dostepnosc_ewidencji,
        nazwa="Rozliczenie najmu prywatnego",
        opis="Sposób rozliczenia najmu prywatnego od daty do daty, z udziałem albo bez.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRozliczenieNajmu,
        wykonaj=usluga_ustalenia.zapisz_rozliczenie_najmu,
        pola=(
            PoleWejscia("od", "Początek rozliczenia"),
            PoleWejscia(
                "do",
                "Koniec rozliczenia",
                podpowiedz="Bez wpisu koniec roku z daty początku.",
                nieobowiazkowe=True,
            ),
            PoleWejscia("sposob", "Sposób rozliczenia", nazwy=_NAZWY_SPOSOBU_NAJMU),
            PoleWejscia(
                "udzial_licznik",
                "Udział, licznik",
                podpowiedz="Tylko przy rozliczeniu według udziału.",
                podstaw=lambda _k: "1",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                "udzial_mianownik",
                "Udział, mianownik",
                podpowiedz="Tylko przy rozliczeniu według udziału.",
                podstaw=lambda _k: "2",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                "data_oswiadczenia",
                "Data oświadczenia",
                podpowiedz="Wymagana przy całości najmu przez podatnika albo małżonka.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Wpis cofniesz w ustaleniach ryczałtu.",
    ),
    Operacja(
        klucz="ryczalt.punkt4_poza_dodaj",
        dzien=lambda p: p.dzien,
        dostepnosc=usluga.dostepnosc_ewidencji,
        nazwa="Przychód punktu 4 spoza firmy",
        opis="Udział podatnika w przychodzie punktu 4 spoza firmy z dnia, po zmniejszeniach.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPunkt4Poza,
        wykonaj=usluga_ustalenia.zapisz_punkt4_poza,
        pola=(
            PoleWejscia("zrodlo", "Źródło przychodu", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(
                "wspolnik_id",
                "Wspólnik, tylko w spółce cywilnej",
                nieobowiazkowe=True,
            ),
            PoleWejscia("dzien", "Dzień przychodu"),
            PoleWejscia("numer", "Numer dowodu"),
            PoleWejscia(
                "kwota",
                "Kwota udziału podatnika w złotych z groszami",
                podpowiedz="Już po zmniejszeniach.",
            ),
            PoleWejscia("kolejnosc", "Kolejność względem wpisów firmy", nazwy=_NAZWY_KOLEJNOSCI),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Wpis cofniesz w ustaleniach ryczałtu.",
    ),
    Operacja(
        klucz="ryczalt.punkt4_poza_potwierdz",
        dzien=lambda p: p.do,
        dostepnosc=usluga.dostepnosc_ewidencji,
        nazwa="Odpowiedź o przychodach spoza firmy",
        opis="Czy były przychody punktu 4 spoza firmy do podanego dnia. Lista jest pełna do tego dnia.",
        skutek=Skutek.ZAPIS,
        polecenie=PotwierdzPunkt4Poza,
        wykonaj=usluga_ustalenia.potwierdz_punkt4_poza,
        pola=(
            PoleWejscia("zrodlo", "Źródło przychodu", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(
                "wspolnik_id",
                "Wspólnik, tylko w spółce cywilnej",
                nieobowiazkowe=True,
            ),
            PoleWejscia("rok", "Rok podatkowy"),
            PoleWejscia("do", "Dzień, do którego lista jest pełna"),
            PoleWejscia("ma_przychody", "Były przychody spoza firmy"),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Wpis cofniesz w ustaleniach ryczałtu.",
    ),
    Operacja(
        klucz="ryczalt.wplaty_sposob",
        dzien=lambda p: date(p.rok, 12, 31),
        dostepnosc=usluga.dostepnosc_ewidencji,
        nazwa="Sposób wpłat zaliczek",
        opis="Miesięczne albo kwartalne wpłaty za rok. W JDG na ryczałcie zapisuje się to w profilu PIT.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszSposobWplat,
        wykonaj=usluga_ustalenia.zapisz_sposob_wplat,
        pola=(
            PoleWejscia("rok", "Rok podatkowy"),
            PoleWejscia(
                "wspolnik_id",
                "Wspólnik, tylko w spółce cywilnej",
                nieobowiazkowe=True,
            ),
            PoleWejscia("sposob", "Sposób wpłat", nazwy=_NAZWY_SPOSOBU_WPLAT),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Zapisz poprzedni sposób jeszcze raz.",
    ),
    Operacja(
        klucz="ryczalt.ustalenie_cofnij",
        nazwa="Cofnij wpis ustaleń",
        opis="Cofa rozliczenie najmu, odpowiedź, kwotę punktu 4 albo sposób wpłat wybrany z listy ustaleń.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijUstalenie,
        wykonaj=usluga_ustalenia.cofnij_ustalenie,
        pola=(
            PoleWejscia("tabela", "Rodzaj wpisu", nazwy=_NAZWY_TABELI),
            PoleWejscia("wiersz_id", "Numer wpisu"),
            PoleWejscia("powod", "Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=lambda wynik: wynik.zdanie),
        cofniecie="Cofniętego wpisu nie przywrócisz. Dodaj go od nowa.",
    ),
)
