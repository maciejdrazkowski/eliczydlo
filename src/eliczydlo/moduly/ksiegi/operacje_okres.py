"""Operacje roku obrotowego: lista lat, otwarcie, zakończenie i usunięcie. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_okres import (
    OkresObrotowy,
    OtworzOkres,
    PodstawaZamkniecia,
    PokazOkresy,
    PropozycjaOkresu,
    RodzajOkresu,
    UsunOkres,
    WynikOkresow,
    ZakonczOkres,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_RODZAJU = (
    (RodzajOkresu.ZWYKLY, "Zwykły rok"),
    (RodzajOkresu.PIERWSZY, "Pierwszy rok, przyjęty od początku"),
    (RodzajOkresu.PIERWSZY_POLACZONY, "Pierwszy rok łączony z następnym"),
    (RodzajOkresu.PO_ZMIANIE, "Rok po zmianie roku obrotowego"),
    (RodzajOkresu.KONIEC_KSIAG, "Koniec ksiąg"),
)

_NAZWY_PODSTAWY = (
    (PodstawaZamkniecia.ZAKONCZENIE_DZIALALNOSCI, "Zakończenie działalności"),
    (PodstawaZamkniecia.PRZEKSZTALCENIE, "Przekształcenie"),
    (PodstawaZamkniecia.PRZEJECIE_JEDNOSTKI, "Przejęcie jednostki"),
    (PodstawaZamkniecia.PODZIAL_LUB_POLACZENIE, "Podział albo połączenie"),
    (PodstawaZamkniecia.OGLOSZENIE_UPADLOSCI, "Ogłoszenie upadłości"),
    (PodstawaZamkniecia.OTWARCIE_LIKWIDACJI, "Otwarcie likwidacji"),
)

_DANE_OKRESU: tuple[KolumnaWyniku[OkresObrotowy], ...] = (
    KolumnaWyniku(nazwa="nazwa", naglowek="Rok"),
    KolumnaWyniku(nazwa="od", naglowek="Od"),
    KolumnaWyniku(nazwa="do", naglowek="Do"),
)


def _propozycja(k: Kontekst) -> PropozycjaOkresu | None:
    return usluga.proponuj_okres(k, k.zegar.dzis())


def _nazwa_propozycji(k: Kontekst) -> str:
    propozycja = _propozycja(k)
    return "" if propozycja is None or propozycja.nazwa is None else propozycja.nazwa


def _od_propozycji(k: Kontekst) -> str:
    propozycja = _propozycja(k)
    return "" if propozycja is None else propozycja.od.isoformat()


def _do_propozycji(k: Kontekst) -> str:
    propozycja = _propozycja(k)
    return "" if propozycja is None or propozycja.do is None else propozycja.do.isoformat()


def _dzien_otwarcia(p: OtworzOkres) -> date:
    return p.od


def _dzien_zakonczenia(p: ZakonczOkres) -> date:
    return p.do


def _zdanie_otwarcia(w: OkresObrotowy) -> str:
    return f"Otwarto rok obrotowy {w.nazwa}, od {w.od:%d.%m.%Y} do {w.do:%d.%m.%Y}."


def _zdanie_zakonczenia(w: OkresObrotowy) -> str:
    return f"Rok obrotowy {w.nazwa} kończy się {w.do:%d.%m.%Y}."


def _zdanie_usuniecia(zdanie: str) -> str:
    return zdanie


def _usun(k: Kontekst, p: UsunOkres) -> str:
    usluga.usun_okres(k, p)
    return f"Usunięto rok obrotowy o numerze {p.okres_obrotowy_id}."


def _pytanie_zakonczenia(w: OkresObrotowy) -> str:
    return f"Zakończyć rok {w.nazwa}, od {w.od:%d.%m.%Y} do {w.do:%d.%m.%Y}?"


def _pytanie_usuniecia(w: OkresObrotowy) -> str:
    return f"Usunąć rok {w.nazwa}, od {w.od:%d.%m.%Y} do {w.do:%d.%m.%Y}?"


def _bez_blokady(_: OkresObrotowy) -> str:
    return ""


def _blokada_zakonczenia(w: OkresObrotowy) -> str:
    return "Zamknięty rok nie zmienia się." if w.zamkniety else ""


def _blokada_usuniecia(w: OkresObrotowy) -> str:
    return "Zamknięty rok nie jest do usunięcia." if w.zamkniety else ""


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaKsiegi = (
    Operacja[OtworzOkres, OkresObrotowy, Never, Never]
    | Operacja[ZakonczOkres, OkresObrotowy, Never, OkresObrotowy]
    | Operacja[UsunOkres, str, Never, OkresObrotowy]
    | Operacja[PokazOkresy, WynikOkresow, OkresObrotowy, Never]
)

OPERACJE: tuple[OperacjaKsiegi, ...] = (
    Operacja(
        klucz="ksiegi.okres_otworz",
        nazwa="Otwórz rok obrotowy",
        opis="Nowy rok obrotowy po ostatnim albo w luce między latami. Daty podpowiada program",
        skutek=Skutek.ZAPIS,
        polecenie=OtworzOkres,
        wykonaj=usluga.otworz_okres,
        pola=(
            PoleWejscia(nazwa="nazwa", etykieta="Nazwa roku", podstaw=_nazwa_propozycji),
            PoleWejscia(nazwa="od", etykieta="Pierwszy dzień roku", podstaw=_od_propozycji),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień roku", podstaw=_do_propozycji),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj roku", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(
                nazwa="przyjety_od",
                etykieta="Pierwszy dzień przyjętego roku, tylko przy pierwszym roku",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="podstawa_zamkniecia",
                etykieta="Przyczyna zamknięcia ksiąg, tylko przy koniec ksiąg",
                nazwy=_NAZWY_PODSTAWY,
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_otwarcia),
        cofniecie="Usuń rok obrotowy, jeśli jest ostatni i nie ma w nim dekretów.",
        dzien=_dzien_otwarcia,
        cofa_operacja=CofaOperacja(operacja="ksiegi.okres_usun", pole_polecenia="okres_obrotowy_id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="ksiegi.okres_zakoncz",
        nazwa="Zakończ rok obrotowy",
        opis="Skraca ostatni rok do dnia zakończenia ksiąg, np. przy likwidacji",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczOkres,
        wykonaj=usluga.zakoncz_okres,
        pola=(
            PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Numer roku"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień roku"),
            PoleWejscia(nazwa="podstawa_zamkniecia", etykieta="Przyczyna zamknięcia ksiąg", nazwy=_NAZWY_PODSTAWY),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zakonczenia),
        cofniecie="Zakończenia nie cofa się. Zapis zostaje w dzienniku.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_zakoncz_okres,
            pytanie=_pytanie_zakonczenia,
            dane=_DANE_OKRESU,
            przycisk="Zakończ rok",
        ),
        dzien=_dzien_zakonczenia,
    ),
    Operacja(
        klucz="ksiegi.okres_usun",
        nazwa="Usuń rok obrotowy",
        opis="Usuwa pusty ostatni rok, bez dekretów i bez zamknięcia ksiąg",
        skutek=Skutek.ZAPIS,
        polecenie=UsunOkres,
        wykonaj=_usun,
        pola=(PoleWejscia(nazwa="okres_obrotowy_id", etykieta="Numer roku"),),
        wynik=WynikKarta(zdanie=_zdanie_usuniecia),
        cofniecie="Usunięcia nie cofa się. Zapis zostaje w dzienniku.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_usun_okres,
            pytanie=_pytanie_usuniecia,
            dane=_DANE_OKRESU,
            przycisk="Usuń rok",
        ),
    ),
    Operacja(
        klucz="ksiegi.okresy",
        nazwa="Lata obrotowe",
        opis="Lista lat obrotowych z datami i rodzajem",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOkresy,
        wykonaj=usluga.pokaz_okresy,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="nazwa", naglowek="Nazwa"),
                KolumnaWyniku(nazwa="od", naglowek="Od"),
                KolumnaWyniku(nazwa="do", naglowek="Do"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
            ),
            pusto="Nie ma lat obrotowych.",
            dodaj="ksiegi.okres_otworz",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ksiegi.okres_zakoncz",
                    z_wiersza=(("okres_obrotowy_id", "id"),),
                    blokada=_blokada_zakonczenia,
                ),
                CzynnoscWiersza(
                    operacja="ksiegi.okres_usun",
                    z_wiersza=(("okres_obrotowy_id", "id"),),
                    blokada=_blokada_usuniecia,
                ),
            ),
        ),
        menu=Menu("Księgi", 10, widoczne=usluga.prowadzi_ksiegi_dzis),
    ),
)
