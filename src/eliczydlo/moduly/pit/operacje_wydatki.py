"""Operacja kosztu wydatku: sprawdzenie, czy wydatek jest kosztem. Tylko odczyt, bez reguł i bez zapisu."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_wydatki
from eliczydlo.moduly.pit.dane_wydatki import (
    Nabycie,
    RodzajWydatku,
    SprawdzWierzytelnosc,
    SprawdzWydatek,
    WynikWierzytelnosci,
    WynikWydatku,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU: tuple[tuple[RodzajWydatku, str], ...] = (
    (RodzajWydatku.REPREZENTACJA, "Reprezentacja, np. usługi gastronomiczne"),
    (RodzajWydatku.GRZYWNA, "Grzywna albo kara pieniężna z postępowania"),
    (RodzajWydatku.KARA_ZA_WADY_LUB_ZWLOKE, "Kara umowna za wady albo zwłokę"),
    (RodzajWydatku.KARA_UMOWNA_INNA, "Inna kara umowna, np. za odstąpienie od umowy"),
    (RodzajWydatku.FINANSOWANIE_INWESTYCJI, "Odsetki, prowizja albo różnice kursowe od pożyczki na inwestycję"),
    (RodzajWydatku.SKLADKI_OD_NAGROD_Z_ZYSKU, "Składki od nagród wypłaconych z dochodu po opodatkowaniu"),
    (RodzajWydatku.PAPIERY_WARTOSCIOWE, "Nabycie udziałów, akcji albo papierów wartościowych"),
    (RodzajWydatku.UBYTEK_AKCYZOWY, "Ubytek wyrobów akcyzowych albo akcyza od ubytku"),
)


def _dzien(p: SprawdzWydatek) -> date:
    return p.dzien


def _zdanie(w: WynikWydatku) -> str:
    return w.zdanie


_NAZWY_NABYCIA: tuple[tuple[Nabycie, str], ...] = (
    (Nabycie.PAKIET, "Pakiet co najmniej 100 wierzytelności kupiony w jednej transakcji"),
    (Nabycie.POJEDYNCZA, "Pojedyncza wierzytelność z własną ceną"),
)


def _dzien_wierzytelnosci(p: SprawdzWierzytelnosc) -> date:
    return p.okres_do


def _zdanie_wierzytelnosci(w: WynikWierzytelnosci) -> str:
    return w.zdanie


OPERACJE_WYDATKI: tuple[Operacja[SprawdzWydatek, WynikWydatku, Never, Never], ...] = (
    Operacja(
        klucz="pit.wydatek_koszt",
        nazwa="Czy wydatek jest kosztem",
        opis="Sprawdza, czy wydatek jest kosztem uzyskania przychodów i w jakiej kwocie. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWydatek,
        wykonaj=usluga_wydatki.sprawdz_wydatek,
        pola=(
            PoleWejscia(
                nazwa="dzien",
                etykieta="Dzień poniesienia wydatku",
                podpowiedz="Od tego dnia zależy, która wersja przepisu obowiązuje.",
            ),
            PoleWejscia(
                nazwa="rodzaj",
                etykieta="Rodzaj wydatku",
                nazwy=_NAZWY_RODZAJU,
                podpowiedz=(
                    "Kara za zwłokę w dostawie towaru albo wykonaniu usługi to kara za wady albo zwłokę. "
                    "Program przyjmuje szerszy odczyt przepisu, więc zwykłe opóźnienie też wybierz tutaj."
                ),
            ),
            PoleWejscia(nazwa="kwota", etykieta="Kwota z dokumentu w złotych z groszami"),
            PoleWejscia(
                nazwa="inwestycja_trwa",
                etykieta="Czy inwestycja trwa w dniu naliczenia, tylko przy odsetkach od pożyczki na inwestycję",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="ubytek_zwolniony_z_akcyzy",
                etykieta="Czy ubytek jest zwolniony z akcyzy, tylko przy ubytku akcyzowym",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie,
            pola=(KolumnaWyniku(nazwa="koszt", naglowek="Koszt uzyskania przychodów"),),
        ),
        dzien=_dzien,
        dostepnosc=usluga_wydatki.dostepnosc,
    ),
)

OPERACJE_WIERZYTELNOSCI: tuple[Operacja[SprawdzWierzytelnosc, WynikWierzytelnosci, Never, Never], ...] = (
    Operacja(
        klucz="pit.wierzytelnosc_nabyta",
        nazwa="Nabyta wierzytelność",
        opis="Sprawdza, ile z nabytej wierzytelności jest kosztem i dochodem w okresie. Nic nie zapisuje",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzWierzytelnosc,
        wykonaj=usluga_wydatki.sprawdz_wierzytelnosc,
        pola=(
            PoleWejscia(
                nazwa="okres_od",
                etykieta="Początek okresu rozliczeniowego",
                podpowiedz="Pierwszy dzień okresu, w którym spłacono albo zbyto wierzytelność.",
            ),
            PoleWejscia(
                nazwa="okres_do",
                etykieta="Koniec okresu rozliczeniowego",
                podpowiedz="Od tego dnia zależy, która wersja przepisu obowiązuje.",
            ),
            PoleWejscia(nazwa="nabycie", etykieta="Sposób nabycia", nazwy=_NAZWY_NABYCIA),
            PoleWejscia(
                nazwa="liczba",
                etykieta="Liczba wierzytelności w jednej transakcji",
                podpowiedz="Przy pojedynczej wierzytelności wpisz 1.",
            ),
            PoleWejscia(nazwa="cena", etykieta="Cena nabycia w złotych z groszami"),
            PoleWejscia(
                nazwa="przychod_okresu",
                etykieta="Spłaty i zbycie w okresie bez opłat, odsetek i kar",
            ),
            PoleWejscia(
                nazwa="oplaty_i_odsetki",
                etykieta="Opłaty i odsetki naliczone po dniu nabycia",
            ),
            PoleWejscia(
                nazwa="potracone_wczesniej",
                etykieta="Koszt potrącony w poprzednich okresach",
                podpowiedz="Program go nie zna, więc wpisz kwotę z poprzednich rozliczeń.",
            ),
        ),
        wynik=WynikKarta(
            zdanie=_zdanie_wierzytelnosci,
            pola=(
                KolumnaWyniku(nazwa="koszt", naglowek="Koszt uzyskania przychodów"),
                KolumnaWyniku(nazwa="dochod", naglowek="Dochód"),
                KolumnaWyniku(nazwa="poza_rozliczeniem", naglowek="Poza rozliczeniem"),
            ),
        ),
        dzien=_dzien_wierzytelnosci,
        dostepnosc=usluga_wydatki.dostepnosc_wierzytelnosci,
    ),
)
