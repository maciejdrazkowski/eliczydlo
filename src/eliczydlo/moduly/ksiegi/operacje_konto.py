"""Operacje planu kont: lista, dodanie, zmiana i wczytanie wzorca. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_konto import (
    DodajKonto,
    KontoPlanu,
    ListaKont,
    PokazKonta,
    RodzajKonta,
    TypSalda,
    WczytajPlanWzorcowy,
    ZmienKonto,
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
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_RODZAJU = (
    (RodzajKonta.BILANSOWE, "Bilansowe"),
    (RodzajKonta.WYNIKOWE, "Wynikowe"),
    (RodzajKonta.POZABILANSOWE, "Pozabilansowe"),
)

_NAZWY_TYPU_SALDA = (
    (TypSalda.WN, "Wn"),
    (TypSalda.MA, "Ma"),
    (TypSalda.DWUSTRONNE, "Dwustronne"),
)


def _dzis(k: Kontekst) -> str:
    return k.zegar.dzis().isoformat()


def _zdanie_dodania(w: KontoPlanu) -> str:
    return f"Dodano konto {w.numer} {w.nazwa}."


def _zdanie_zmiany(w: KontoPlanu) -> str:
    return f"Zmieniono konto {w.numer}."


def _zdanie_planu(w: ListaKont) -> str:
    return f"Wczytano plan kont: {len(w.wiersze)} kont."


def _bez_blokady(_: KontoPlanu) -> str:
    return ""


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKonta = (
    Operacja[PokazKonta, ListaKont, KontoPlanu, Never]
    | Operacja[DodajKonto, KontoPlanu, Never, Never]
    | Operacja[ZmienKonto, KontoPlanu, Never, Never]
    | Operacja[WczytajPlanWzorcowy, ListaKont, Never, Never]
)

OPERACJE: tuple[OperacjaKonta, ...] = (
    Operacja(
        klucz="ksiegi.konta",
        nazwa="Plan kont",
        opis="Konta planu z numerem, nazwą, rodzajem i stroną salda",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKonta,
        wykonaj=usluga.pokaz_konta,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień, na który pokazać plan", podstaw=_dzis),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="numer", naglowek="Konto"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="typ_salda", naglowek="Strona salda", nazwy=_NAZWY_TYPU_SALDA),
                KolumnaWyniku(nazwa="w_dniu", naglowek="W dniu"),
            ),
            pusto="Plan kont jest pusty. Wczytaj plan wzorcowy albo dodaj konto.",
            dodaj="ksiegi.konto_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ksiegi.konto_zmien",
                    z_wiersza=(("konto_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Księgi", 20, widoczne=usluga.prowadzi_ksiegi_dzis),
    ),
    Operacja(
        klucz="ksiegi.konto_dodaj",
        nazwa="Dodaj konto",
        opis="Konto syntetyczne z trzema cyframi albo analityczne po kropce. Analityka dziedziczy rodzaj i stronę salda",
        skutek=Skutek.ZAPIS,
        polecenie=DodajKonto,
        wykonaj=usluga.dodaj_konto,
        pola=(
            PoleWejscia(
                nazwa="numer",
                etykieta="Numer konta: trzy cyfry, albo trzy cyfry, kropka i symbol dla analityki",
            ),
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa konta"),
            PoleWejscia(
                nazwa="rodzaj",
                etykieta="Rodzaj konta, tylko dla syntetyki",
                nazwy=_NAZWY_RODZAJU,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="typ_salda",
                etykieta="Strona salda, tylko dla syntetyki",
                nazwy=_NAZWY_TYPU_SALDA,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="w_dniu",
                etykieta="Ujmować operacje w dniu ich dokonania, tylko dla syntetyki",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Konta nie usuwa się. Zapis zostaje w dzienniku.",
    ),
    Operacja(
        klucz="ksiegi.konto_zmien",
        nazwa="Zmień konto",
        opis="Zmienia nazwę i to, czy operacje ujmuje się w dniu dokonania. Numer i rodzaj zostają",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienKonto,
        wykonaj=usluga.zmien_konto,
        pola=(
            PoleWejscia(nazwa="konto_id", etykieta="Numer konta"),
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa konta"),
            PoleWejscia(nazwa="w_dniu", etykieta="Ujmować operacje w dniu ich dokonania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zmiany),
        cofniecie="Zmiany nie cofa się. Poprzednia nazwa zostaje w dzienniku.",
    ),
    Operacja(
        klucz="ksiegi.plan_wzorcowy",
        nazwa="Wczytaj plan wzorcowy",
        opis="Wczytuje wzorcowy plan kont, gdy plan jest pusty",
        skutek=Skutek.ZAPIS,
        polecenie=WczytajPlanWzorcowy,
        wykonaj=usluga.wczytaj_plan_wzorcowy,
        pola=(),
        wynik=WynikKarta(zdanie=_zdanie_planu),
        cofniecie="Wczytania nie cofa się. Zapisy zostają w dzienniku.",
    ),
)
