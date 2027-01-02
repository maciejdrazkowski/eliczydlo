"""Operacje nieodpłatnych przekazań VAT: zapis i cofnięcie z potwierdzeniem oraz lista prezentów osób. Żadnych reguł ani SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.vat import usluga_przekazanie as usluga
from eliczydlo.moduly.vat.dane_przekazanie import (
    CofnijPrzekazanie,
    ListaSumOsob,
    PodgladCofniecia,
    PodgladPrzekazania,
    PolecenieRoku,
    RodzajPrzekazania,
    SumaOsoby,
    WyborStawki,
    WynikCofniecia,
    WynikPrzekazania,
    ZapiszPrzekazanie,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst

_NAZWY_RODZAJU = (
    (RodzajPrzekazania.TOWAR_CELE_OSOBISTE, "Towar na cele osobiste"),
    (RodzajPrzekazania.TOWAR_DAROWIZNA, "Darowizna towaru"),
    (RodzajPrzekazania.PREZENT, "Prezent"),
    (RodzajPrzekazania.PROBKA, "Próbka"),
    (RodzajPrzekazania.UZYCIE_TOWARU, "Użycie towaru z firmy"),
    (RodzajPrzekazania.USLUGA_CELE_OSOBISTE, "Usługa na cele osobiste"),
    (RodzajPrzekazania.USLUGA_INNA, "Usługa inna"),
)
_NAZWY_STAWKI = (
    (WyborStawki.PODSTAWOWA, "Stawka podstawowa"),
    (WyborStawki.OBNIZONA, "Stawka obniżona 8 %"),
    (WyborStawki.OBNIZONA_DRUGA, "Stawka obniżona 5 %"),
)

_POLA_ZAPISU = (
    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj przekazania", nazwy=_NAZWY_RODZAJU),
    PoleWejscia(nazwa="dzien", etykieta="Dzień przekazania"),
    PoleWejscia(nazwa="opis", etykieta="Opis"),
    PoleWejscia(nazwa="osoba", etykieta="Osoba, której przekazano prezent", nieobowiazkowe=True),
    PoleWejscia(nazwa="wartosc", etykieta="Wartość bez VAT: cena nabycia, koszt wytworzenia albo koszt usługi"),
    PoleWejscia(
        nazwa="cena_jednostkowa",
        etykieta="Cena jednej sztuki bez VAT, gdy prezent bez osoby",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="cel_firmowy", etykieta="Przekazanie na cele związane z działalnością"),
    PoleWejscia(
        nazwa="prawo_do_odliczenia",
        etykieta="Przy zakupie przysługiwało odliczenie VAT",
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="probka_spelnia_warunki",
        etykieta="Próbka spełnia warunki art. 7 ust. 7",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="pojazd_50", etykieta="Pojazd z odliczeniem 50 %"),
    PoleWejscia(nazwa="stawka", etykieta="Stawka", nazwy=_NAZWY_STAWKI),
)

_POLA_COFNIECIA = (
    PoleWejscia(nazwa="prezent_id", etykieta="Numer prezentu z listy", nieobowiazkowe=True),
    PoleWejscia(nazwa="wpis_id", etykieta="Numer wpisu VAT przekazania", nieobowiazkowe=True),
    PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
)

_POLA_ROKU = (PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),)


def _zdanie_zapisu(w: WynikPrzekazania) -> str:
    zdanie = "Zapisano przekazanie z wpisem VAT." if w.wpis_id is not None else "Zapisano przekazanie bez wpisu VAT."
    if w.do_poprawy:
        zdanie += f" Wcześniejsze prezenty tej osoby dostały wpis VAT: {', '.join(str(n) for n in w.do_poprawy)}."
    return zdanie


def _prezenty(k: Kontekst, p: PolecenieRoku) -> ListaSumOsob:
    return ListaSumOsob(wiersze=usluga.prezenty(k, p))


def _zdanie_cofniecia(w: WynikCofniecia) -> str:
    zdanie = "Cofnięto przekazanie."
    if w.zdjeto_vat:
        zdanie += f" Zdjęto VAT z prezentów: {', '.join(str(n) for n in w.zdjeto_vat)}."
    if w.uwagi:
        zdanie += " " + " ".join(w.uwagi)
    return zdanie


_KOLUMNY_PREZENTOW: tuple[KolumnaWyniku[SumaOsoby], ...] = (
    KolumnaWyniku(nazwa="osoba", naglowek="Osoba"),
    KolumnaWyniku(nazwa="suma_roku", naglowek="Suma roku"),
    KolumnaWyniku(nazwa="liczba", naglowek="Liczba prezentów"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPrzekazania = (
    Operacja[ZapiszPrzekazanie, WynikPrzekazania, Never, PodgladPrzekazania]
    | Operacja[CofnijPrzekazanie, WynikCofniecia, Never, PodgladCofniecia]
    | Operacja[PolecenieRoku, ListaSumOsob, SumaOsoby, Never]
)

OPERACJE: tuple[OperacjaPrzekazania, ...] = (
        Operacja(
        klucz="vat.przekazanie_dodaj",
        nazwa="Zapisz nieodpłatne przekazanie",
        opis="Przekazanie towaru, usługi albo prezentu: liczy VAT, zapisuje prezent osoby i wpis VAT, gdy podlega opodatkowaniu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszPrzekazanie,
        wykonaj=usluga.zapisz_przekazanie,
        pola=_POLA_ZAPISU,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij przekazanie operacją vat.przekazanie_cofnij.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zapisu,
            pytanie=lambda p: f"Zapisać przekazanie z podstawą {wartosc_tekst(p.podstawa, Jednostka.ZL)}?",
            dane=(
                KolumnaWyniku("podstawa", "Podstawa"),
                KolumnaWyniku("podatek", "VAT"),
                KolumnaWyniku("wpisy", "Wpisy VAT"),
                KolumnaWyniku("uwagi", "Uwagi"),
            ),
            przycisk="Zapisz przekazanie",
        ),
    ),
    Operacja(
        klucz="vat.przekazanie_cofnij",
        nazwa="Cofnij nieodpłatne przekazanie",
        opis="Cofa przekazanie po numerze prezentu albo wpisu VAT. Cofnięty prezent zdejmuje VAT z pozostałych prezentów, które spadły poniżej limitu.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijPrzekazanie,
        wykonaj=usluga.cofnij_przekazanie,
        pola=_POLA_COFNIECIA,
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Dodaj przekazanie ponownie.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_cofniecia,
            pytanie=lambda _p: "Cofnąć przekazanie?",
            dane=(
                KolumnaWyniku("skutki", "Skutki"),
                KolumnaWyniku("uwagi", "Uwagi"),
            ),
            przycisk="Cofnij przekazanie",
        ),
    ),
    Operacja(
        klucz="vat.prezenty",
        nazwa="Prezenty osób w roku",
        opis="Suma prezentów każdej osoby w roku z ewidencji VAT, z liczbą prezentów.",
        skutek=Skutek.ODCZYT,
        polecenie=PolecenieRoku,
        wykonaj=_prezenty,
        pola=_POLA_ROKU,
        wynik=WynikLista(
            kolumny=_KOLUMNY_PREZENTOW,
            pusto="Nie ma prezentów w ewidencji osób za ten rok.",
        ),
    ),
)
