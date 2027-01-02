"""Operacje pełnomocnictw: lista na dzień oraz dodanie, zakończenie i wycofanie wpisu. Bez reguł, SQL i sieci."""

from __future__ import annotations

from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_pelnomocnictwo as usluga
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import (
    DodajPelnomocnictwo,
    ListaPelnomocnictw,
    Pelnomocnictwo,
    PokazPelnomocnictwa,
    PostacPelnomocnictwa,
    RodzajPelnomocnictwa,
    WycofajPelnomocnictwo,
    WycofanyWpis,
    ZakonczPelnomocnictwo,
    Zakonczenie,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta, WynikLista
from eliczydlo.silnik.kontekst import Kontekst

_NAZWY_RODZAJU: tuple[tuple[Enum, str], ...] = (
    (RodzajPelnomocnictwa.OGOLNE, "ogólne"),
    (RodzajPelnomocnictwa.SZCZEGOLNE, "szczególne"),
    (RodzajPelnomocnictwa.DO_DORECZEN, "do doręczeń"),
    (RodzajPelnomocnictwa.DO_DEKLARACJI, "do deklaracji"),
    (RodzajPelnomocnictwa.KSEF, "KSeF"),
)
_NAZWY_POSTACI: tuple[tuple[Enum, str], ...] = (
    (PostacPelnomocnictwa.ELEKTRONICZNA, "elektroniczna"),
    (PostacPelnomocnictwa.PAPIEROWA, "papierowa"),
    (PostacPelnomocnictwa.USTNIE_DO_PROTOKOLU, "ustnie do protokołu"),
)
_NAZWY_ZAKONCZENIA: tuple[tuple[Enum, str], ...] = (
    (Zakonczenie.ODWOLANIE, "odwołanie"),
    (Zakonczenie.WYPOWIEDZENIE, "wypowiedzenie"),
)

_KOLUMNY: tuple[KolumnaWyniku[Pelnomocnictwo], ...] = (
    KolumnaWyniku(nazwa="id", naglowek="Nr"),
    KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
    KolumnaWyniku(nazwa="pelnomocnik", naglowek="Pełnomocnik"),
    KolumnaWyniku(nazwa="zakres", naglowek="Zakres"),
    KolumnaWyniku(nazwa="skutek_od", naglowek="Od"),
    KolumnaWyniku(nazwa="skutek_do", naglowek="Do"),
)


def _zdanie_dodania(p: Pelnomocnictwo) -> str:
    return (
        f"Zapisano pełnomocnictwo nr {p.id}. Sprawdź, czy od tego pełnomocnictwa trzeba zapłacić. "
        "Opłatę liczy operacja rdzen.pelnomocnictwo_oplata."
    )


def _zdanie_zakonczenia(p: Pelnomocnictwo) -> str:
    return f"Zakończono pełnomocnictwo nr {p.id}."


def _zdanie_wycofania(w: WycofanyWpis) -> str:
    return f"Wycofano wpis pełnomocnictwa nr {w.id}."


def _lista(k: Kontekst, p: PokazPelnomocnictwa) -> ListaPelnomocnictw:
    return ListaPelnomocnictw(wiersze=usluga.pelnomocnictwa(k, p.dzien))


def _dodaj(k: Kontekst, p: DodajPelnomocnictwo) -> Pelnomocnictwo:
    return usluga.dodaj_pelnomocnictwo(k, p)


def _zakoncz(k: Kontekst, p: ZakonczPelnomocnictwo) -> Pelnomocnictwo:
    return usluga.zakoncz_pelnomocnictwo(k, p)


def _wycofaj(k: Kontekst, p: WycofajPelnomocnictwo) -> WycofanyWpis:
    return usluga.wycofaj_pelnomocnictwo(k, p)


type OperacjaPelnomocnictw = (
    Operacja[PokazPelnomocnictwa, ListaPelnomocnictw, Pelnomocnictwo, Never]
    | Operacja[DodajPelnomocnictwo, Pelnomocnictwo, Never, Never]
    | Operacja[ZakonczPelnomocnictwo, Pelnomocnictwo, Never, Never]
    | Operacja[WycofajPelnomocnictwo, WycofanyWpis, Never, Never]
)

OPERACJE_PELNOMOCNICTW: tuple[OperacjaPelnomocnictw, ...] = (
    Operacja(
        klucz="ordynacja.pelnomocnictwa",
        nazwa="Pełnomocnictwa",
        opis="Pokazuje pełnomocnictwa czynne w wybranym dniu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazPelnomocnictwa,
        wykonaj=_lista,
        pola=(PoleWejscia(nazwa="dzien", etykieta="Dzień"),),
        wynik=WynikLista(
            kolumny=_KOLUMNY,
            pusto="Nie ma pełnomocnictw czynnych w tym dniu.",
            dodaj="ordynacja.pelnomocnictwo_dodaj",
        ),
    ),
    Operacja(
        klucz="ordynacja.pelnomocnictwo_dodaj",
        nazwa="Dodaj pełnomocnictwo",
        opis="Zapisuje pełnomocnictwo i liczy dzień jego skutku oraz końca.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajPelnomocnictwo,
        wykonaj=_dodaj,
        pola=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj pełnomocnictwa", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="postac", etykieta="Postać", nazwy=_NAZWY_POSTACI),
            PoleWejscia(nazwa="awaria_systemu", etykieta="Składane na papierze z powodu awarii systemu?"),
            PoleWejscia(nazwa="pelnomocnik", etykieta="Pełnomocnik"),
            PoleWejscia(
                nazwa="identyfikator",
                etykieta="Identyfikator pełnomocnika",
                podpowiedz="NIP albo PESEL, jeśli go podano.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="zawodowy", etykieta="Pełnomocnik jest adwokatem, radcą prawnym albo doradcą podatkowym?"),
            PoleWejscia(nazwa="zakres", etykieta="Zakres pełnomocnictwa"),
            PoleWejscia(nazwa="wplynelo", etykieta="Dzień wpływu"),
            PoleWejscia(nazwa="do", etykieta="Ważne do", nieobowiazkowe=True),
            PoleWejscia(nazwa="numer_crpo", etykieta="Numer CRPO", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_dodania),
        cofniecie="Pomyłkowy wpis wycofaj z podaniem powodu.",
    ),
    Operacja(
        klucz="ordynacja.pelnomocnictwo_zakoncz",
        nazwa="Zakończ pełnomocnictwo",
        opis="Zapisuje odwołanie albo wypowiedzenie pełnomocnictwa i liczy jego koniec.",
        skutek=Skutek.ZAPIS,
        polecenie=ZakonczPelnomocnictwo,
        wykonaj=_zakoncz,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Pełnomocnictwo"),
            PoleWejscia(nazwa="zakonczenie", etykieta="Sposób zakończenia", nazwy=_NAZWY_ZAKONCZENIA),
            PoleWejscia(nazwa="oswiadczono", etykieta="Dzień odwołania albo wypowiedzenia"),
            PoleWejscia(nazwa="wplynelo", etykieta="Dzień wpływu zawiadomienia"),
            PoleWejscia(nazwa="zwolniony", etykieta="Mocodawca zwolnił pełnomocnika z dalszego działania?"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zakonczenia),
        cofniecie="Pomyłkowy wpis wycofaj z podaniem powodu.",
    ),
    Operacja(
        klucz="ordynacja.pelnomocnictwo_wycofaj",
        nazwa="Wycofaj wpis pełnomocnictwa",
        opis="Wycofuje pomyłkowy wpis pełnomocnictwa z podaniem powodu.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajPelnomocnictwo,
        wykonaj=_wycofaj,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Pełnomocnictwo"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
    ),
)
