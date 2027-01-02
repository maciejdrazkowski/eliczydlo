"""Operacje ulgi na złe długi CIT (art. 18f): lista kandydatów, wpis odpowiedzi i cofnięcie wpisu."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.cit import usluga_zle_dlugi as usluga
from eliczydlo.moduly.cit.dane_roznice import ZrodloPrzychodow
from eliczydlo.moduly.cit.dane_zle_dlugi import (
    CofnijZlyDlug,
    KandydatZlegoDlugu,
    ListaZlychDlugow,
    PokazZleDlugi,
    UjmijZlyDlug,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista

_NAZWY_ZRODLA = ((ZrodloPrzychodow.INNE, "Inne przychody"), (ZrodloPrzychodow.KAPITALOWE, "Przychody kapitałowe"))


def _zdanie_zapisu(numer: int) -> str:
    return f"Zapisano wpis ulgi na złe długi nr {numer}."


def _zdanie_cofniecia(_wynik: None) -> str:
    return "Cofnięto wpis ulgi na złe długi."


type OperacjaZleDlugi = (
    Operacja[PokazZleDlugi, ListaZlychDlugow, KandydatZlegoDlugu, Never]
    | Operacja[UjmijZlyDlug, int, Never, Never]
    | Operacja[CofnijZlyDlug, None, Never, Never]
)

OPERACJE_ZLE_DLUGI: tuple[OperacjaZleDlugi, ...] = (
    Operacja(
        klucz="cit.zle_dlugi",
        nazwa="Ulga na złe długi",
        opis="Rozrachunki z terminem w okresie, które czekają na odpowiedź do ulgi z art. 18f.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazZleDlugi,
        wykonaj=usluga.zle_dlugi,
        pola=(PoleWejscia(nazwa="okres", etykieta="Okres"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="rozrachunek_id", naglowek="Rozrachunek"),
                KolumnaWyniku(nazwa="numer_dokumentu", naglowek="Numer dokumentu"),
                KolumnaWyniku(nazwa="termin", naglowek="Termin zapłaty"),
                KolumnaWyniku(nazwa="nieuregulowane", naglowek="Nieuregulowane"),
            ),
            pusto="Nie ma rozrachunków, które czekają na wpis do ulgi na złe długi.",
            dodaj="cit.zly_dlug_ujmij",
        ),
        menu=Menu("CIT", 50),
    ),
    Operacja(
        klucz="cit.zly_dlug_ujmij",
        nazwa="Dodaj wpis ulgi na złe długi",
        opis="Zapisuje odpowiedzi do rozrachunku potrzebne do ulgi z art. 18f.",
        skutek=Skutek.ZAPIS,
        polecenie=UjmijZlyDlug,
        wykonaj=usluga.ujmij_zly_dlug,
        pola=(
            PoleWejscia(nazwa="rozrachunek_id", etykieta="Numer rozrachunku"),
            PoleWejscia(nazwa="okres", etykieta="Okres"),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło przychodów", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="postepowanie", etykieta="Czy dłużnik jest w postępowaniu", nieobowiazkowe=True),
            PoleWejscia(
                nazwa="opodatkowana_w_polsce",
                etykieta="Czy wierzytelność jest opodatkowana w Polsce",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="w_kosztach_inaczej", etykieta="Czy wierzytelność jest ujęta w kosztach inaczej"),
            PoleWejscia(nazwa="wybrana", etykieta="Czy wierzyciel wybrał ulgę"),
            PoleWejscia(
                nazwa="data_dokumentu",
                etykieta="Data dokumentu, tylko dla bilansu otwarcia",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="kwota_ujeta",
                etykieta="Kwota ujęta w przychodach albo kosztach, tylko dla bilansu otwarcia",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wpis cofniesz operacją cofnięcia wpisu ulgi.",
    ),
    Operacja(
        klucz="cit.zly_dlug_cofnij",
        nazwa="Cofnij wpis ulgi na złe długi",
        opis="Cofa czynny wpis ulgi, gdy rok nie jest zamknięty.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZlyDlug,
        wykonaj=usluga.cofnij_zly_dlug,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Cofnięcia nie cofa się. Wpis dodasz ponownie.",
    ),
)
