"""Operacje komunikatów KSeF: lista, dodanie, zakończenie i cofnięcie. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.faktury import usluga_komunikaty as usluga
from eliczydlo.moduly.faktury.baza import RodzajKomunikatu, WierszKomunikatu
from eliczydlo.moduly.faktury.usluga_komunikaty import (
    CofnijKomunikat,
    DodajKomunikat,
    ListaKomunikatow,
    PokazKomunikaty,
    WynikKomunikatu,
    ZakonczKomunikat,
    nazwa_rodzaju,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_RODZAJU = tuple((rodzaj, nazwa_rodzaju(rodzaj)) for rodzaj in RodzajKomunikatu)


def _zdanie(w: WynikKomunikatu) -> str:
    return w.zdanie


_KOLUMNY_KOMUNIKATOW: tuple[KolumnaWyniku[WierszKomunikatu], ...] = (
    KolumnaWyniku(nazwa="id", naglowek="Nr"),
    KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
    KolumnaWyniku(nazwa="zamieszczono", naglowek="Zamieszczono"),
    KolumnaWyniku(nazwa="zakonczono", naglowek="Zakończono", brak="trwa"),
    KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKomunikatu = (
    Operacja[PokazKomunikaty, ListaKomunikatow, WierszKomunikatu, Never]
    | Operacja[DodajKomunikat, WynikKomunikatu, Never, Never]
    | Operacja[ZakonczKomunikat, WynikKomunikatu, Never, Never]
    | Operacja[CofnijKomunikat, WynikKomunikatu, Never, Never]
)

OPERACJE: tuple[OperacjaKomunikatu, ...] = (
    Operacja(
        klucz="faktury.komunikaty",
        nazwa="Komunikaty KSeF",
        opis="Czynne komunikaty ministra o niedostępności i awariach KSeF, z dniem zakończenia",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKomunikaty,
        wykonaj=usluga.pokaz,
        pola=(),
        wynik=WynikLista(
            kolumny=_KOLUMNY_KOMUNIKATOW,
            pusto="Nie ma czynnych komunikatów o awarii KSeF.",
            dodaj="faktury.komunikat_dodaj",
        ),
    ),
    Operacja(
        klucz="faktury.komunikat_dodaj",
        nazwa="Dodaj komunikat KSeF",
        opis="Komunikat ministra przepisany z Biuletynu albo środków przekazu",
        skutek=Skutek.ZAPIS,
        polecenie=DodajKomunikat,
        wykonaj=usluga.dodaj,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj komunikatu", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(
                nazwa="zamieszczono",
                etykieta="Pierwszy dzień niedostępności albo awarii",
            ),
            PoleWejscia(
                nazwa="zakonczono",
                etykieta="Dzień zakończenia, gdy ministerstwo go ogłosiło",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zrodlo",
                etykieta="Skąd komunikat, np. Biuletyn Informacji Publicznej",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofa_operacja=CofaOperacja("faktury.komunikat_cofnij", "komunikat_id", "id"),
    ),
    Operacja(
        klucz="faktury.komunikat_zakoncz",
        nazwa="Zakończ komunikat KSeF",
        opis="Wpisuje dzień zakończenia awarii albo niedostępności. Wpisuje się raz",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczKomunikat,
        wykonaj=usluga.zakoncz,
        pola=(
            PoleWejscia(nazwa="komunikat_id", etykieta="Nr komunikatu"),
            PoleWejscia(nazwa="zakonczono", etykieta="Dzień zakończenia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Cofnij komunikat i wpisz go od nowa.",
    ),
    Operacja(
        klucz="faktury.komunikat_cofnij",
        nazwa="Cofnij komunikat KSeF",
        opis="Cofa błędny komunikat, a zostaje ślad w dzienniku",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijKomunikat,
        wykonaj=usluga.cofnij,
        pola=(
            PoleWejscia(nazwa="komunikat_id", etykieta="Nr komunikatu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wpisz komunikat od nowa.",
    ),
)
