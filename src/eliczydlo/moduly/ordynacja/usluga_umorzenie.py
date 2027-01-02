"""Usługa umorzeń zaległości: zapis i wycofanie wpisu oraz lista. Kwotę umorzoną do zobowiązania liczy `usluga_decyzja.objete_decyzja`."""

from __future__ import annotations

import re
from datetime import date

from eliczydlo.moduly.ordynacja import baza_umorzenie as baza
from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_umorzenie import (
    Umorzenie,
    WycofajUmorzenie,
    ZapiszUmorzenie,
    ZrodloUmorzenia,
)
from eliczydlo.moduly.ordynacja.usluga_decyzja import okres_zobowiazania
from eliczydlo.moduly.rdzen.usluga_osoby import osoba_wspolnika
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.umorzenie_okres",
    "ordynacja.umorzenie_przyszle",
    "ordynacja.umorzenie_kwota",
    "ordynacja.umorzenie_milczace",
    "ordynacja.umorzenie_nieznane",
)

# Zasady milczącego załatwienia wchodzą w życie 1.01.2027, tak jak reguła `ordynacja.milczace_okres` (DU/2026/875 art. 20 ust. 1).
_MILCZACO_OD = date(2027, 1, 1)
# Art. 31 ustawy o systemie ubezpieczeń społecznych nie wymienia art. 67a, więc dla składek nie ma milczącego umorzenia.
_SKLADKOWE: frozenset[Zobowiazanie67a] = frozenset({Zobowiazanie67a.SKLADKA_ZDROWOTNA, Zobowiazanie67a.ZUS_DRA})
_ROCZNE: frozenset[Zobowiazanie67a] = frozenset(
    {Zobowiazanie67a.DOPLATA_ZEZNANIA, Zobowiazanie67a.RYCZALT_ROCZNY, Zobowiazanie67a.CIT_ROCZNY}
)
# W spółce cywilnej te należności płaci wspólnik, a nie spółka.
_WYMAGA_WSPOLNIKA: frozenset[Zobowiazanie67a] = frozenset(
    {
        Zobowiazanie67a.ZALICZKA_PIT,
        Zobowiazanie67a.DOPLATA_ZEZNANIA,
        Zobowiazanie67a.RYCZALT,
        Zobowiazanie67a.RYCZALT_ROCZNY,
        Zobowiazanie67a.SKLADKA_ZDROWOTNA,
    }
)
_WZOR_ROCZNEGO = re.compile(r"[0-9]{4}")
_WZOR_MIESIECZNEGO = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def okres_z_tekstu(zobowiazanie: Zobowiazanie67a, tekst: str) -> Okres:
    # Rozliczenie roczne ma jeden okres w roku, więc zapis i odczyt wymagają RRRR, a reszta RRRR-MM.
    if zobowiazanie in _ROCZNE:
        if _WZOR_ROCZNEGO.fullmatch(tekst) is None:
            raise _zly_okres()
        return Okres.rok(int(tekst))
    if _WZOR_MIESIECZNEGO.fullmatch(tekst) is None:
        raise _zly_okres()
    return Okres.miesiac(int(tekst[:4]), int(tekst[5:]))


def zapisz_umorzenie(k: Kontekst, p: ZapiszUmorzenie) -> int:
    okres = okres_zobowiazania(p.zobowiazanie, okres_z_tekstu(p.zobowiazanie, p.okres))
    if p.skutek > k.zegar.dzis():
        raise Odmowa(
            "ordynacja.umorzenie_przyszle",
            "Ten dzień jeszcze nie nadszedł.",
            "Zapisz umorzenie po tym dniu.",
            pole="skutek",
        )
    if p.naleznosc < 0 or p.odsetki < 0 or p.naleznosc + p.odsetki == 0:
        raise Odmowa(
            "ordynacja.umorzenie_kwota",
            "Podaj umorzoną należność albo odsetki.",
            "Przepisz kwoty z decyzji albo wniosku.",
            pole="naleznosc",
        )
    if p.zrodlo is ZrodloUmorzenia.MILCZACO and (p.skutek < _MILCZACO_OD or p.zobowiazanie in _SKLADKOWE):
        raise Odmowa(
            "ordynacja.umorzenie_milczace",
            "Ta sprawa nie może być załatwiona milcząco.",
            "Wpisz dane z decyzji.",
            pole="zrodlo",
        )
    osoba_id = _osoba_zapisu(k, p)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.umorzenie_zapisz")
        umorzenie_id = baza.dodaj_umorzenie(k.conn, p, okres, osoba_id, k.zegar.teraz())
    return umorzenie_id


def wycofaj_umorzenie(k: Kontekst, p: WycofajUmorzenie) -> None:
    if baza.wczytaj_umorzenie(k.conn, p.umorzenie_id) is None:
        raise Odmowa(
            "ordynacja.umorzenie_nieznane",
            "Nie ma takiego umorzenia.",
            "Odśwież listę umorzeń i wybierz jeszcze raz.",
            pole="umorzenie_id",
        )
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.umorzenie_wycofaj")
        baza.wycofaj_umorzenie(k.conn, p.umorzenie_id, p.powod, k.zegar.teraz())


def umorzenia(
    k: Kontekst,
    zobowiazanie: Zobowiazanie67a,
    okres: Okres,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> tuple[Umorzenie, ...]:
    return baza.czynne_umorzenia(
        k.conn, zobowiazanie, okres_zobowiazania(zobowiazanie, okres), _osoba_odczytu(k, wspolnik_id, osoba_id)
    )


def _zly_okres() -> Odmowa:
    return Odmowa(
        "ordynacja.umorzenie_okres",
        "Okres podaj jako RRRR-MM, a dla rozliczeń rocznych jako RRRR.",
        "Popraw okres.",
        pole="okres",
    )


def _osoba_odczytu(k: Kontekst, wspolnik_id: str | None, osoba_id: int | None) -> int | None:
    if wspolnik_id is not None and osoba_id is not None:
        raise Odmowa(
            "ordynacja.decyzja_dwie_osoby",
            "Podano jednocześnie wspólnika i osobę.",
            "Zostaw jedno z tych pól.",
            pole="osoba_id",
        )
    if osoba_id is not None:
        return osoba_id
    return osoba_wspolnika(k, wspolnik_id)


def _osoba_zapisu(k: Kontekst, p: ZapiszUmorzenie) -> int | None:
    if p.wspolnik_id is not None and p.osoba_id is not None:
        raise Odmowa(
            "ordynacja.decyzja_dwie_osoby",
            "Podano jednocześnie wspólnika i osobę.",
            "Zostaw jedno z tych pól.",
            pole="osoba_id",
        )
    forma = k.firma.na_dzien(p.skutek).forma
    if p.osoba_id is not None:
        if not (p.zobowiazanie in _SKLADKOWE and forma is Forma.SPOLKA_ZOO):
            raise Odmowa(
                "ordynacja.decyzja_osoba",
                "Osobę wskazuje się tylko przy składkach jedynego wspólnika spółki z o.o.",
                "Usuń wybór osoby.",
                pole="osoba_id",
            )
        return p.osoba_id
    if p.wspolnik_id is None:
        if forma is Forma.SPOLKA_CYWILNA and p.zobowiazanie in _WYMAGA_WSPOLNIKA:
            raise Odmowa(
                "ordynacja.decyzja_bez_wspolnika",
                "Tę należność płaci wspólnik, a nie spółka.",
                "Wybierz wspólnika z decyzji.",
                pole="wspolnik_id",
            )
        return None
    return osoba_wspolnika(k, p.wspolnik_id)
