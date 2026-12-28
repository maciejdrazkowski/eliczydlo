"""Ewidencja wyposażenia — warstwa usług dla wiersza poleceń.

Model (`eliczydlo.wyposazenie.model`) zna tabelę i walidację. Tutaj
dochodzi to, czego wymaga każda zmiana stanu w tym programie: koperta
kontekstu, transakcja i wpis w dzienniku zdarzeń w tej samej transakcji.
Polecenie `wyposazenie dodaj` i każdy przyszły ekran wołają JEDNĄ funkcję.

Odczyt (`lista`) idzie prosto z modelu i nie zakłada koperty — czytanie
niczego nie zmienia."""

from __future__ import annotations

import sqlite3

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.wyposazenie import model
from eliczydlo.wyposazenie.model import Wyposazenie

__all__ = [
    "Wyposazenie",
    "NieprawidloweDaneError",
    "dodaj",
    "lista",
]


def dodaj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_nabycia: str | None,
    data_przyjecia: str | None,
    numer_dowodu_zakupu: str | None,
    nazwa: str | None,
    cena_nabycia: str | None,
    uwagi: str | None = None,
) -> Wyposazenie:
    """Dopisuje pozycję do ewidencji wyposażenia i zwraca ją z nadaną
    liczbą porządkową.

    Brak któregokolwiek z pięciu pól obowiązkowych to
    `wyposazenie.zle_dane` z nazwą pola i flagą, którą je podać — PRZED
    jakimkolwiek zapisem, więc po odmowie nie zostaje ani wiersz, ani
    wpis dziennika.

    Ewidencja towarzyszy KPiR (kolumna 15 księgi), więc podmiot na księgach handlowych dostaje
    odmowę PRZED zapisem. Ta sama brama stoi przed poleceniem CLI, a strona i okno pokazują to
    pole tylko podmiotom z KPiR."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    with operacja(conn, kontekst):
        with transakcja(conn):
            id_wiersza = model.zapisz(
                conn,
                data_nabycia=data_nabycia,
                data_przyjecia=data_przyjecia,
                numer_dowodu_zakupu=numer_dowodu_zakupu,
                nazwa=nazwa,
                cena_nabycia=cena_nabycia,
                uwagi=uwagi,
            )
            pozycja = next(p for p in model.lista(conn) if p.id == id_wiersza)
            dziennik.zapisz(
                conn,
                "wyposazenie_dodane",
                "wyposazenie",
                dane_po={
                    "lp": pozycja.lp,
                    "data_nabycia": pozycja.data_nabycia,
                    "data_przyjecia": pozycja.data_przyjecia,
                    "numer_dowodu_zakupu": pozycja.numer_dowodu_zakupu,
                    "nazwa": pozycja.nazwa,
                    "cena_nabycia": pozycja.cena_nabycia,
                },
                encja_id=id_wiersza,
            )
            return pozycja


def zlikwiduj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    id_pozycji: int | None,
    data_likwidacji: str | None,
    przyczyna_likwidacji: str | None,
) -> None:
    """Likwiduje pozycję ewidencji: wiersz zostaje, a wykaz składników pomija ją od dnia likwidacji.

    Ta sama brama co w `dodaj`: ewidencja towarzyszy KPiR, więc podmiot na księgach handlowych dostaje odmowę
    przed zapisem. Likwidacja nie księguje niczego w KPiR. Wpis dziennika powstaje w tej samej transakcji co zmiana."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    with operacja(conn, kontekst):
        with transakcja(conn):
            model.zlikwiduj(
                conn,
                id_pozycji=id_pozycji,
                data_likwidacji=data_likwidacji,
                przyczyna_likwidacji=przyczyna_likwidacji,
            )
            dziennik.zapisz(
                conn,
                "wyposazenie_zlikwidowane",
                "wyposazenie",
                dane_po={
                    "data_likwidacji": data_likwidacji,
                    "przyczyna_likwidacji": przyczyna_likwidacji,
                },
                encja_id=id_pozycji,
            )


def lista(conn: sqlite3.Connection) -> tuple[Wyposazenie, ...]:
    """Ewidencja wyposażenia w kolejności liczby porządkowej."""
    return model.lista(conn)
