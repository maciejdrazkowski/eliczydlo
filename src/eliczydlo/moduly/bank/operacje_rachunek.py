"""Operacje rachunków: lista, dodanie, domyślny, zmiana, wycofanie, przywrócenie i rachunek ZUS. Bez reguł, SQL i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.bank import usluga_rachunek
from eliczydlo.moduly.bank.dane_rachunek import (
    DodajRachunek,
    ListaRachunkow,
    PodgladRachunku,
    PokazRachunki,
    PrzywrocRachunek,
    Rachunek,
    RodzajRachunku,
    UstawDomyslny,
    UstawRachunekZus,
    WycofajRachunek,
    Wlasciciel,
    ZapisanyRachunek,
    ZmienRachunek,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_CZYJE = (
    (Wlasciciel.WLASNY, "Rachunki firmy"),
    (Wlasciciel.KONTRAHENT, "Rachunki kontrahentów"),
)
_NAZWY_RODZAJU = (
    (RodzajRachunku.ROZLICZENIOWY, "Rozliczeniowy"),
    (RodzajRachunku.VAT, "VAT, tylko w złotych"),
    (RodzajRachunku.INNY, "Inny"),
)
_COFNIECIE_PRZYWROC = "Na liście rachunków możesz przywrócić ten rachunek."
_COFNIECIE_WYCOFAJ = "Na liście rachunków możesz wycofać ten rachunek."
_COFNIECIE_POPRZEDNIA = "Zapisz poprzednią wartość jeszcze raz."


def _pytanie_dodania(p: PodgladRachunku) -> str:
    return f"Dodać rachunek {p.iban} w walucie {p.waluta}?"


def _pytanie_domyslnego(p: PodgladRachunku) -> str:
    if p.dotad_domyslny is None:
        return f"Ustawić rachunek {p.iban} jako domyślny na fakturach?"
    return f"Zamienić domyślny rachunek {p.dotad_domyslny} na {p.iban}?"


def _zdanie_zapisu(w: ZapisanyRachunek) -> str:
    return f"Zapisano rachunek {w.iban}."


def _zdanie_zus(_: int) -> str:
    return "Zapisano rachunek składkowy ZUS."


_KOLUMNY_RACHUNKOW: tuple[KolumnaWyniku[Rachunek], ...] = (
    KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"),
    KolumnaWyniku(nazwa="iban", naglowek="Numer"),
    KolumnaWyniku(nazwa="waluta", naglowek="Waluta"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaRachunku = (
    Operacja[PokazRachunki, ListaRachunkow, Rachunek, Never]
    | Operacja[DodajRachunek, ZapisanyRachunek, Never, PodgladRachunku]
    | Operacja[UstawDomyslny, ZapisanyRachunek, Never, PodgladRachunku]
    | Operacja[ZmienRachunek, ZapisanyRachunek, Never, Never]
    | Operacja[WycofajRachunek, ZapisanyRachunek, Never, Never]
    | Operacja[PrzywrocRachunek, ZapisanyRachunek, Never, Never]
    | Operacja[UstawRachunekZus, int, Never, Never]
)

OPERACJE_RACHUNKU: tuple[OperacjaRachunku, ...] = (
    Operacja(
        klucz="bank.rachunki",
        nazwa="Rachunki",
        opis="Rachunki firmy i kontrahentów. Numer z wyciągu, którego nie ma na liście, dostaje uwagę.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazRachunki,
        wykonaj=usluga_rachunek.rachunki_lista,
        pola=(PoleWejscia(nazwa="czyje", etykieta="Czyje rachunki", nazwy=_NAZWY_CZYJE, nieobowiazkowe=True),),
        wynik=WynikLista(
            kolumny=_KOLUMNY_RACHUNKOW,
            pusto="Nie ma rachunków.",
            dodaj="bank.rachunek_dodaj",
        ),
        menu=Menu("Bank", 20),
    ),
    Operacja(
        klucz="bank.rachunek_dodaj",
        nazwa="Dodaj rachunek",
        opis="Rachunek firmy albo kontrahenta z numerem, walutą i rodzajem",
        skutek=Skutek.ZAPIS,
        polecenie=DodajRachunek,
        wykonaj=usluga_rachunek.dodaj_rachunek,
        pola=(
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa rachunku"),
            PoleWejscia(nazwa="iban", etykieta="Numer rachunku"),
            PoleWejscia(nazwa="bank", etykieta="Nazwa banku", nieobowiazkowe=True),
            PoleWejscia(nazwa="waluta", etykieta="Waluta, trzy litery"),
            PoleWejscia(nazwa="domyslny", etykieta="Ustawić jako domyślny na fakturach"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj rachunku", nazwy=_NAZWY_RODZAJU),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu, pola=(KolumnaWyniku(nazwa="iban", naglowek="Numer"),)),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_rachunek.podglad_dodania,
            pytanie=_pytanie_dodania,
            dane=(
                KolumnaWyniku(nazwa="iban", naglowek="Numer rachunku"),
                KolumnaWyniku(nazwa="waluta", naglowek="Waluta"),
            ),
            przycisk="Dodaj rachunek",
        ),
        cofniecie=_COFNIECIE_WYCOFAJ,
    ),
    Operacja(
        klucz="bank.rachunek_domyslny",
        nazwa="Ustaw domyślny rachunek",
        opis="Rachunek drukowany na fakturach. Może być tylko jeden i musi być czynny rachunek firmy",
        skutek=Skutek.ZAPIS,
        polecenie=UstawDomyslny,
        wykonaj=usluga_rachunek.ustaw_domyslny,
        pola=(PoleWejscia(nazwa="rachunek_id", etykieta="Rachunek"),),
        wynik=WynikKarta(zdanie=_zdanie_zapisu, pola=(KolumnaWyniku(nazwa="iban", naglowek="Numer"),)),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_rachunek.podglad_domyslnego,
            pytanie=_pytanie_domyslnego,
            dane=(
                KolumnaWyniku(nazwa="iban", naglowek="Numer rachunku"),
                KolumnaWyniku(nazwa="dotad_domyslny", naglowek="Był domyślny"),
            ),
            przycisk="Ustaw domyślny",
        ),
        cofniecie=_COFNIECIE_POPRZEDNIA,
    ),
    Operacja(
        klucz="bank.rachunek_zmien",
        nazwa="Zmień nazwę i walutę rachunku",
        opis="Nazwa i waluta rachunku. Zmiany waluty nie przejdzie, gdy rachunek ma rozliczone przelewy",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienRachunek,
        wykonaj=usluga_rachunek.zmien_rachunek,
        pola=(
            PoleWejscia(nazwa="rachunek_id", etykieta="Rachunek"),
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa rachunku"),
            PoleWejscia(nazwa="waluta", etykieta="Waluta, trzy litery"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu, pola=(KolumnaWyniku(nazwa="iban", naglowek="Numer"),)),
        cofniecie=_COFNIECIE_POPRZEDNIA,
    ),
    Operacja(
        klucz="bank.rachunek_wycofaj",
        nazwa="Wycofaj rachunek",
        opis="Rachunek przestaje być na liście czynnych. Jego wiersz zostaje, a przelewy się nie zmieniają",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajRachunek,
        wykonaj=usluga_rachunek.wycofaj_rachunek,
        pola=(
            PoleWejscia(nazwa="rachunek_id", etykieta="Rachunek"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu, pola=(KolumnaWyniku(nazwa="iban", naglowek="Numer"),)),
        cofniecie=_COFNIECIE_PRZYWROC,
    ),
    Operacja(
        klucz="bank.rachunek_przywroc",
        nazwa="Przywróć rachunek",
        opis="Zdejmuje wycofanie z rachunku",
        skutek=Skutek.ZAPIS,
        polecenie=PrzywrocRachunek,
        wykonaj=usluga_rachunek.przywroc_rachunek,
        pola=(PoleWejscia(nazwa="rachunek_id", etykieta="Rachunek"),),
        wynik=WynikKarta(zdanie=_zdanie_zapisu, pola=(KolumnaWyniku(nazwa="iban", naglowek="Numer"),)),
        cofniecie=_COFNIECIE_POPRZEDNIA,
    ),
    Operacja(
        klucz="bank.rachunek_zus_ustaw",
        nazwa="Rachunek składkowy ZUS",
        opis="Rachunek, z którego firma płaci składki. Zapisuje się od podanego dnia",
        skutek=Skutek.ZAPIS,
        polecenie=UstawRachunekZus,
        wykonaj=usluga_rachunek.ustaw_rachunek_zus,
        pola=(
            PoleWejscia(nazwa="numer", etykieta="Numer rachunku"),
            PoleWejscia(nazwa="od", etykieta="Od dnia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zus, pola=()),
        cofniecie=_COFNIECIE_POPRZEDNIA,
    ),
)
