"""Operacje roku podatkowego i ustawień CIT: odczyt roku, odpowiedzi o roku i zapis ustawień z potwierdzeniem."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import (
    OpiszRok,
    PodgladProfilu,
    PokazRok,
    PoprawProfil,
    RodzajPodatnika,
    RodzajRoku,
    SposobZaliczek,
    StatusCit,
    WynikRok,
    WynikZapisu,
    ZapiszProfil,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU_ROKU = (
    (RodzajRoku.ZWYKLY, "Zwykły, 12 miesięcy kalendarzowych"),
    (RodzajRoku.PIERWSZY, "Pierwszy rok działalności"),
    (RodzajRoku.PO_ZMIANIE, "Po zmianie roku, od 12 do 23 miesięcy"),
    (RodzajRoku.SKROCONY, "Skrócony, do 12 miesięcy"),
)
_NAZWY_RODZAJU_PODATNIKA = (
    (RodzajPodatnika.ZWYKLY, "Zwykły podatnik"),
    (RodzajPodatnika.BANK, "Bank"),
    (RodzajPodatnika.BANK_SPOLDZIELCZY_ALBO_SKOK, "Bank spółdzielczy albo SKOK"),
    (RodzajPodatnika.GRUPA_KAPITALOWA, "Podatkowa grupa kapitałowa"),
    (RodzajPodatnika.FUNDACJA_RODZINNA, "Fundacja rodzinna"),
)
_NAZWY_STATUSU = (
    (StatusCit.MALY, "Mały podatnik"),
    (StatusCit.ROZPOCZYNAJACY, "Rozpoczynający działalność"),
    (StatusCit.POZOSTALY, "Pozostały podatnik"),
    (StatusCit.RYCZALT, "Ryczałt od dochodów spółek"),
)
_NAZWY_ZALICZEK = (
    (SposobZaliczek.MIESIECZNA, "Miesięczne"),
    (SposobZaliczek.KWARTALNA, "Kwartalne"),
)
_DANE_PROFILU: tuple[KolumnaWyniku[PodgladProfilu], ...] = (
    KolumnaWyniku(nazwa="od", naglowek="Od dnia"),
    KolumnaWyniku(nazwa="status", naglowek="Status podatnika", nazwy=_NAZWY_STATUSU),
    KolumnaWyniku(nazwa="zaliczki", naglowek="Zaliczki", nazwy=_NAZWY_ZALICZEK),
    KolumnaWyniku(nazwa="podstawa", naglowek="Podstawa"),
)


def _zdanie_wyniku(w: WynikRok) -> str:
    return w.zdanie


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return w.zdanie


def _dzien_odpowiedzi(p: OpiszRok) -> date:
    return p.rok


def _dzien_profilu(p: ZapiszProfil) -> date:
    return p.od


def _dzien_poprawy(p: PoprawProfil) -> date:
    return p.od


def _pytanie_profilu(p: PodgladProfilu) -> str:
    return f"Zapisać ustawienia CIT od {p.od:%d.%m.%Y}?"


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaRok = (
    Operacja[PokazRok, WynikRok, Never, Never]
    | Operacja[OpiszRok, WynikZapisu, Never, Never]
    | Operacja[ZapiszProfil, WynikZapisu, Never, PodgladProfilu]
    | Operacja[PoprawProfil, WynikZapisu, Never, PodgladProfilu]
)

OPERACJE_ROK: tuple[OperacjaRok, ...] = (
    Operacja(
        klucz="cit.rok_pokaz",
        nazwa="Rok podatkowy",
        opis="Rok podatkowy dla dnia, z jego początkiem i końcem",
        skutek=Skutek.ODCZYT,
        polecenie=PokazRok,
        wykonaj=usluga_rok.pokaz_rok,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień w roku podatkowym"),),
        wynik=WynikKarta(zdanie=_zdanie_wyniku),
    ),
    Operacja(
        klucz="cit.rok_opisz",
        nazwa="Odpowiedzi o roku podatkowym",
        opis="Rodzaj roku, rodzaj podatnika, dzień rozpoczęcia działalności i numer roku",
        skutek=Skutek.ZAPIS,
        polecenie=OpiszRok,
        wykonaj=usluga_rok.opisz_rok,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Dzień w roku podatkowym"),
            PoleWejscia(nazwa="rodzaj_roku", etykieta="Rodzaj roku", nazwy=_NAZWY_RODZAJU_ROKU),
            PoleWejscia(
                nazwa="rodzaj_podatnika",
                etykieta="Rodzaj podatnika",
                nazwy=_NAZWY_RODZAJU_PODATNIKA,
            ),
            PoleWejscia(nazwa="dzien_rozpoczecia", etykieta="Dzień rozpoczęcia działalności"),
            PoleWejscia(nazwa="numer_roku", etykieta="Numer roku od rozpoczęcia działalności"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz odpowiedzi jeszcze raz z poprawną wartością.",
        dzien=_dzien_odpowiedzi,
    ),
    Operacja(
        klucz="cit.profil_zapisz",
        nazwa="Ustawienia CIT od dnia",
        opis="Status podatnika i sposób wpłacania zaliczek od dnia, z podglądem przed zapisem",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszProfil,
        wykonaj=usluga_rok.zapisz_profil,
        pola=(
            PoleWejscia(nazwa="od", etykieta="Od dnia"),
            PoleWejscia(nazwa="status", etykieta="Status podatnika", nazwy=_NAZWY_STATUSU),
            PoleWejscia(nazwa="zaliczki", etykieta="Zaliczki", nazwy=_NAZWY_ZALICZEK),
            PoleWejscia(nazwa="podstawa", etykieta="Skąd wiadomo, że status jest taki"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_rok.podglad_zapisu_profilu,
            pytanie=_pytanie_profilu,
            dane=_DANE_PROFILU,
            przycisk="Zapisz ustawienie",
        ),
        cofniecie="Popraw ustawienie na liście okresów.",
        dzien=_dzien_profilu,
    ),
    Operacja(
        klucz="cit.profil_popraw",
        nazwa="Popraw ustawienia CIT",
        opis="Zmiana istniejącego ustawienia CIT, stan przed i po trafia do dziennika",
        skutek=Skutek.ZAPIS,
        polecenie=PoprawProfil,
        wykonaj=usluga_rok.popraw_profil,
        pola=(
            PoleWejscia(nazwa="profil_id", etykieta="Numer ustawienia"),
            PoleWejscia(nazwa="od", etykieta="Od dnia"),
            PoleWejscia(nazwa="status", etykieta="Status podatnika", nazwy=_NAZWY_STATUSU),
            PoleWejscia(nazwa="zaliczki", etykieta="Zaliczki", nazwy=_NAZWY_ZALICZEK),
            PoleWejscia(nazwa="podstawa", etykieta="Skąd wiadomo, że status jest taki"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_rok.podglad_poprawy_profilu,
            pytanie=_pytanie_profilu,
            dane=_DANE_PROFILU,
            przycisk="Popraw ustawienie",
        ),
        cofniecie="Popraw ustawienie jeszcze raz.",
        dzien=_dzien_poprawy,
    ),
)
