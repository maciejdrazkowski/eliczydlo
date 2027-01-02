"""Operacje rozrachunków: lista na dzień, kandydaci do rozliczenia, zmiana terminu, rozliczenie i cofnięcie.

Żadnych reguł ani SQL tutaj. Formularz zbiera pola, a usługa je sprawdza. Kandydaci są odczytem osobnej
operacji, żeby użytkownik wybrał zapis z listy zamiast szukać numeru ręcznie.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_rozrachunki import (
    CofnijRozliczenie,
    KandydatRozliczenia,
    ListaKandydatow,
    ListaRozrachunkow,
    PokazKandydatow,
    PokazRozrachunki,
    RozliczRozrachunek,
    WierszRozrachunku,
    ZmienTermin,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.wybor import Dostepnosc, Stan


def _dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    # Ta sama reguła co `usluga_okres.wymagaj_ksiag`, ale jako stan do pokazania, a nie wyjątek.
    if k.firma.na_dzien(dzien).ksiega is Ksiega.KSIEGI_RACHUNKOWE:
        return Dostepnosc(stan=Stan.LICZY, odmowa=None)
    odmowa = Odmowa(
        "ksiegi.nie_prowadzi_ksiag",
        "Firma nie prowadzi ksiąg rachunkowych w tym dniu.",
        "Jeżeli firma przeszła na księgi rachunkowe, zmień rodzaj księgi w danych firmy.",
    )
    return Dostepnosc(stan=Stan.NIE_DOTYCZY, odmowa=odmowa.opis())


def _zdanie_terminu(_: None) -> str:
    return "Zmieniono termin płatności rozrachunku."


def _zdanie_rozliczenia(_: int) -> str:
    return "Zapisano rozliczenie rozrachunku."


def _zdanie_cofniecia(_: None) -> str:
    return "Cofnięto rozliczenie. Storno zostaje w dzienniku."


# Dwie kolumny kwot: w wierszu wypełniona jest tylko ta, której dotyczy strona. Sumy idą z pól wyniku.
_KOLUMNY_LISTY = (
    KolumnaWyniku(nazwa="konto", naglowek="Konto"),
    KolumnaWyniku(nazwa="kontrahent", naglowek="Kontrahent"),
    KolumnaWyniku(nazwa="numer_dowodu", naglowek="Dowód"),
    KolumnaWyniku(nazwa="termin", naglowek="Termin"),
    KolumnaWyniku(nazwa="naleznosc", naglowek="Należność"),
    KolumnaWyniku(nazwa="zobowiazanie", naglowek="Zobowiązanie"),
)
_PANEL_LISTY = (KolumnaWyniku(nazwa="dni_po_terminie", naglowek="Dni po terminie"),)

_KOLUMNY_KANDYDATOW = (
    KolumnaWyniku(nazwa="zapis_id", naglowek="Zapis"),
    KolumnaWyniku(nazwa="numer_dekretu", naglowek="Dekret"),
    KolumnaWyniku(nazwa="dzien", naglowek="Dzień ujęcia"),
    KolumnaWyniku(nazwa="opis", naglowek="Opis"),
    KolumnaWyniku(nazwa="wolna_kwota", naglowek="Do rozliczenia"),
)

type OperacjaRozrachunkow = (
    Operacja[PokazRozrachunki, ListaRozrachunkow, WierszRozrachunku, Never]
    | Operacja[PokazKandydatow, ListaKandydatow, KandydatRozliczenia, Never]
    | Operacja[ZmienTermin, None, Never, Never]
    | Operacja[RozliczRozrachunek, int, Never, Never]
    | Operacja[CofnijRozliczenie, None, Never, Never]
)

OPERACJE: tuple[OperacjaRozrachunkow, ...] = (
    Operacja(
        klucz="ksiegi.rozrachunki",
        nazwa="Rozrachunki",
        opis="Należności i zobowiązania otwarte na wybrany dzień. Pozycja bez terminu ma uwagę",
        skutek=Skutek.ODCZYT,
        polecenie=PokazRozrachunki,
        wykonaj=usluga.rozrachunki,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień"),),
        wynik=WynikLista(
            kolumny=_KOLUMNY_LISTY,
            panel=_PANEL_LISTY,
            pusto="Na ten dzień nie ma otwartych rozrachunków.",
            suma=(("naleznosc", "naleznosci"), ("zobowiazanie", "zobowiazania")),
        ),
        dostepnosc=_dostepnosc,
        dzien=lambda p: p.dzien,
        menu=Menu("Księgi", 80),
    ),
    Operacja(
        klucz="ksiegi.rozrachunek_kandydaci",
        nazwa="Zapisy do rozliczenia",
        opis="Zapisy przeciwnej strony tego samego konta z wolną kwotą, którymi można rozliczyć rozrachunek",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKandydatow,
        wykonaj=usluga.pokaz_kandydatow,
        pola=(PoleWejscia(nazwa="rozrachunek_id", etykieta="Rozrachunek"),),
        wynik=WynikLista(
            kolumny=_KOLUMNY_KANDYDATOW,
            pusto="Nie ma zapisów, którymi można rozliczyć ten rozrachunek.",
        ),
    ),
    Operacja(
        klucz="ksiegi.rozrachunek_termin",
        nazwa="Zmień termin płatności",
        opis="Nowy termin otwartego rozrachunku. Nie może być wcześniejszy niż dzień operacji",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienTermin,
        wykonaj=usluga.zmien_termin,
        pola=(
            PoleWejscia(nazwa="rozrachunek_id", etykieta="Rozrachunek"),
            PoleWejscia(nazwa="termin", etykieta="Nowy termin płatności"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_terminu),
        dostepnosc=_dostepnosc,
        dzien=lambda p: p.termin,
    ),
    Operacja(
        klucz="ksiegi.rozrachunek_rozlicz",
        nazwa="Rozlicz rozrachunek",
        opis="Zdejmuje kwotę z otwartego rozrachunku zapisem przeciwnej strony tego samego konta",
        skutek=Skutek.ZAPIS,
        polecenie=RozliczRozrachunek,
        wykonaj=usluga.rozlicz_rozrachunek,
        pola=(
            PoleWejscia(nazwa="rozrachunek_id", etykieta="Rozrachunek"),
            PoleWejscia(nazwa="zapis_id", etykieta="Zapis rozliczający"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień rozliczenia"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota w złotych"),
            PoleWejscia(nazwa="kwota_waluty", etykieta="Kwota w walucie, tylko rozrachunek walutowy", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_rozliczenia),
        dostepnosc=_dostepnosc,
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="ksiegi.rozliczenie_cofnij",
        nazwa="Cofnij rozliczenie",
        opis="Cofa rozliczenie storniem z podanym dniem. Rozliczenie zostaje w dzienniku",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijRozliczenie,
        wykonaj=usluga.cofnij_rozliczenie,
        pola=(
            PoleWejscia(nazwa="rozliczenie_id", etykieta="Rozliczenie"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień cofnięcia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        dostepnosc=_dostepnosc,
        dzien=lambda p: p.dzien,
    ),
)
