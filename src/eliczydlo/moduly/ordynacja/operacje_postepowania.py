"""Operacje kontroli i postępowań podatkowych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_postepowania as usluga
from eliczydlo.moduly.ordynacja.dane_postepowania import (
    DodajPostepowanie,
    ListaPostepowan,
    PodatekPostepowania,
    PodgladDodania,
    PokazPostepowania,
    Postepowanie,
    RodzajPostepowania,
    WycofajPostepowanie,
    WynikPostepowania,
    WznowPostepowanie,
    ZakonczPostepowanie,
    ZapiszDoreczenie,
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

_NAZWY_RODZAJU = tuple((rodzaj, usluga.nazwa_rodzaju(rodzaj)) for rodzaj in RodzajPostepowania)
_NAZWY_PODATKU = (
    (PodatekPostepowania.VAT, "VAT"),
    (PodatekPostepowania.PIT, "PIT"),
    (PodatekPostepowania.CIT, "CIT"),
)


def _zdanie(w: WynikPostepowania) -> str:
    return w.zdanie


def _dzien_dodania(p: DodajPostepowanie) -> date:
    return p.wszczeto


def _dzien_zakonczenia(p: ZakonczPostepowanie) -> date:
    return p.zakonczono


def _pytanie_dodania(p: PodgladDodania) -> str:
    okres = f"od {p.okres.od:%m.%Y} do {p.okres.do:%m.%Y}"
    return f"Dodać wpis: {usluga.nazwa_rodzaju(p.rodzaj)}, {p.podatek.value}, za okres {okres}?"


def _bez_blokady(_: Postepowanie) -> str:
    return ""


def _blokada_zakonczenia(p: Postepowanie) -> str:
    return "" if p.zakonczono is None else "Ten wpis jest już zakończony."


def _blokada_wznowienia(p: Postepowanie) -> str:
    return "Ten wpis nie jest zakończony." if p.zakonczono is None else ""


def _blokada_doreczenia(p: Postepowanie) -> str:
    if p.rodzaj is RodzajPostepowania.UNIKANIE:
        return ""
    return "To zawiadomienie dotyczy tylko postępowania o unikanie opodatkowania."


def _adres_kontroli_kas(_: Postepowanie) -> str:
    # Odnośnik z listy postępowań prowadzi do listy kontroli celno-skarbowych, ta sama trasa co `adres_operacji`.
    return "/op/ordynacja/kontrole_kas"


def _lista(k: Kontekst, p: PokazPostepowania) -> ListaPostepowan:
    # Typ wyniku rejestr czyta z adnotacji funkcji, więc wykonawca nie może być lambdą.
    return usluga.lista_postepowan(k, p)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaPostepowania = (
    Operacja[DodajPostepowanie, WynikPostepowania, Never, PodgladDodania]
    | Operacja[ZakonczPostepowanie, WynikPostepowania, Never, Never]
    | Operacja[WznowPostepowanie, WynikPostepowania, Never, Never]
    | Operacja[ZapiszDoreczenie, WynikPostepowania, Never, Never]
    | Operacja[WycofajPostepowanie, WynikPostepowania, Never, Never]
    | Operacja[PokazPostepowania, ListaPostepowan, Postepowanie, Never]
)

OPERACJE: tuple[OperacjaPostepowania, ...] = (
    Operacja(
        klucz="ordynacja.postepowanie_dodaj",
        nazwa="Dodaj kontrolę albo postępowanie",
        opis="Zapisuje kontrolę, postępowanie albo unikanie opodatkowania za okres i organ.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajPostepowanie,
        wykonaj=usluga.dodaj,
        pola=(
            # Rodzaj i podatek bez domyślnej wartości: formularz startuje bez wyboru.
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="organ", etykieta="Organ prowadzący sprawę"),
            PoleWejscia(nazwa="podatek", etykieta="Podatek", nazwy=_NAZWY_PODATKU),
            PoleWejscia(nazwa="od_miesiaca", etykieta="Pierwszy miesiąc okresu"),
            PoleWejscia(nazwa="do_miesiaca", etykieta="Ostatni miesiąc okresu"),
            PoleWejscia(nazwa="wszczeto", etykieta="Dzień wszczęcia"),
        ),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga.podglad_dodaj,
            pytanie=_pytanie_dodania,
            dane=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="podatek", naglowek="Podatek", nazwy=_NAZWY_PODATKU),
                KolumnaWyniku(nazwa="okres", naglowek="Okres"),
            ),
            przycisk="Dodaj wpis",
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Błędny wpis wycofaj na liście.",
        cofa_operacja=CofaOperacja(
            operacja="ordynacja.postepowanie_wycofaj", pole_polecenia="postepowanie_id", pole_wyniku="id"
        ),
        dzien=_dzien_dodania,
    ),
    Operacja(
        klucz="ordynacja.postepowanie_zakoncz",
        nazwa="Zakończ wpis",
        opis="Zapisuje dzień zakończenia i decyzję o kwocie podatku, jeśli była.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczPostepowanie,
        wykonaj=usluga.zakoncz,
        pola=(
            PoleWejscia(nazwa="postepowanie_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="zakonczono", etykieta="Dzień zakończenia"),
            PoleWejscia(
                nazwa="decyzja",
                etykieta="Czy decyzja określiła zobowiązanie w kwocie podatku, tylko przy postępowaniu",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wznów wpis na liście.",
        dzien=_dzien_zakonczenia,
    ),
    Operacja(
        klucz="ordynacja.postepowanie_wznow",
        nazwa="Wznów wpis",
        opis="Cofa zakończenie wpisu, żeby można go było zakończyć ponownie.",
        skutek=Skutek.ZAPIS,
        polecenie=WznowPostepowanie,
        wykonaj=usluga.wznow,
        pola=(
            PoleWejscia(nazwa="postepowanie_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód wznowienia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zakończ wpis ponownie.",
    ),
    Operacja(
        klucz="ordynacja.postepowanie_doreczenie",
        nazwa="Zapisz doręczenie zawiadomienia",
        opis="Zapisuje dzień doręczenia zawiadomienia przy postępowaniu o unikanie opodatkowania.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDoreczenie,
        wykonaj=usluga.zapisz_doreczenie,
        pola=(
            PoleWejscia(nazwa="postepowanie_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="doreczono", etykieta="Dzień doręczenia zawiadomienia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz poprawną datę.",
    ),
    Operacja(
        klucz="ordynacja.postepowanie_wycofaj",
        nazwa="Wycofaj wpis",
        opis="Zdejmuje błędny wpis z listy. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPostepowanie,
        wykonaj=usluga.wycofaj,
        pola=(
            PoleWejscia(nazwa="postepowanie_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Dodaj wpis jeszcze raz.",
    ),
    Operacja(
        klucz="ordynacja.postepowania",
        nazwa="Kontrole i postępowania",
        opis="Lista kontroli, postępowań i unikania opodatkowania, bez wycofanych wpisów.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPostepowania,
        wykonaj=_lista,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="podatek", naglowek="Podatek", nazwy=_NAZWY_PODATKU),
                KolumnaWyniku(nazwa="okres", naglowek="Okres"),
                KolumnaWyniku(nazwa="wszczeto", naglowek="Wszczęto"),
                KolumnaWyniku(nazwa="zakonczono", naglowek="Zakończono", brak="w toku"),
            ),
            panel=(
                KolumnaWyniku(nazwa="organ", naglowek="Organ"),
                KolumnaWyniku(nazwa="decyzja", naglowek="Decyzja o kwocie podatku"),
                KolumnaWyniku(nazwa="doreczono_zawiadomienie", naglowek="Doręczono zawiadomienie"),
                KolumnaWyniku(nazwa="id", naglowek="Kontrola celno-skarbowa", adres=_adres_kontroli_kas),
            ),
            pusto="Nie ma zapisanych kontroli ani postępowań.",
            dodaj="ordynacja.postepowanie_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ordynacja.postepowanie_zakoncz",
                    z_wiersza=(("postepowanie_id", "id"),),
                    blokada=_blokada_zakonczenia,
                ),
                CzynnoscWiersza(
                    operacja="ordynacja.postepowanie_wznow",
                    z_wiersza=(("postepowanie_id", "id"),),
                    blokada=_blokada_wznowienia,
                ),
                CzynnoscWiersza(
                    operacja="ordynacja.postepowanie_doreczenie",
                    z_wiersza=(("postepowanie_id", "id"),),
                    blokada=_blokada_doreczenia,
                ),
                CzynnoscWiersza(
                    operacja="ordynacja.postepowanie_wycofaj",
                    z_wiersza=(("postepowanie_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Urząd", 40),
    ),
)
