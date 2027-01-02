"""Wycofanie wpisu kartoteki wspólnika, cofnięcie decyzji o chorobowej i tytule oraz wybór tytułu w granicach okresu.

Każdy zapis najpierw pokazuje podgląd, potem idzie przez potwierdzenie i dziennik w jednej transakcji.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import assert_never

from eliczydlo.moduly.zus import baza, usluga_kartoteka, usluga_zaplata
from eliczydlo.moduly.zus.dane_kartoteka import OkresWspolnika, SkutekZapisu, TytulSkladek, WybierzTytul, WynikZapisu
from eliczydlo.moduly.zus.dane_wspolnik import (
    CofnijDecyzjeWspolnika,
    DecyzjaWspolnika,
    TabelaOkna,
    WycofajOkno,
    WynikTytulu,
    nazwa_tytulu,
)
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

_TABELA_OKNA = {
    TabelaOkna.OKRES: "okres_ubezpieczenia",
    TabelaOkna.ULGA: "ulga_skladkowa",
    TabelaOkna.OKRES_WSPOLNIKA: "okres_wspolnika",
    TabelaOkna.ETAT: "podstawa_etatu",
}
_TABELA_DECYZJI = {
    DecyzjaWspolnika.CHOROBOWA: "okres_wspolnika_chorobowa",
    DecyzjaWspolnika.TYTUL: "okres_wspolnika_tytul",
}
_OPERACJA_WYCOFANIA = "zus.okno_wycofaj"
_OPERACJA_COFNIECIA = "zus.wspolnik_decyzja_cofnij"


@contextmanager
def _odmowy_bazy() -> Iterator[None]:
    # Ograniczenie bazy, np. drugi czynny tytuł w tym samym dniu, staje się odmową z kodem. Inny błąd idzie dalej.
    try:
        yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _dzien(dzien: date) -> str:
    # Dzień bez zera, miesiąc z zerem, jak w zdaniach dla użytkownika: 3.11.2026.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa("zus.brak_powodu", "Podaj powód wycofania.", "Wpisz krótki powód.", pole="powod")


def _skutek_od_do(od: date, do: date | None, dzis: date) -> Okres:
    # Otwarty koniec liczy się do dzisiaj, bo płatności są tylko do tej chwili.
    return Okres(od, max(od, dzis) if do is None else do)


def _wiersz_okna(k: Kontekst, tabela: TabelaOkna, wiersz_id: int) -> tuple[int, date, date | None]:
    wiersz = baza.wiersz_okna(k.conn, _TABELA_OKNA[tabela], wiersz_id)
    if wiersz is None or wiersz[3]:
        raise Odmowa("zus.juz_wycofany", "Ten wpis jest już wycofany.", "Odśwież listę.", pole="wiersz_id")
    osoba_id, od, do, _ = wiersz
    return osoba_id, od, do


def _opis_okna(od: date, do: date | None) -> str:
    return f"od {_dzien(od)} do {'bez końca' if do is None else _dzien(do)}"


def _znikajace(k: Kontekst, tabela: TabelaOkna, wiersz_id: int) -> tuple[str, ...]:
    # Wpisy, które znikną razem z wierszem, pokazuje podgląd, żeby użytkownik nie stracił ulg po cichu.
    match tabela:
        case TabelaOkna.OKRES:
            ulgi = baza.liczba_ulg_okresu(k.conn, wiersz_id)
            return () if ulgi == 0 else (f"Razem z okresem znikną jego ulgi: {ulgi}.",)
        case TabelaOkna.OKRES_WSPOLNIKA:
            decyzje = baza.liczba_czynnych_decyzji(k.conn, wiersz_id)
            return () if decyzje == 0 else (f"Razem z okresem cofnięte zostaną decyzje o chorobowej i tytule: {decyzje}.",)
        case TabelaOkna.ULGA | TabelaOkna.ETAT:
            return ()
        case _:
            assert_never(tabela)


def _wycofaj(k: Kontekst, tabela: TabelaOkna, wiersz_id: int, powod: str) -> None:
    teraz = k.zegar.teraz()
    match tabela:
        case TabelaOkna.OKRES:
            baza.wycofaj_okres_ubezpieczenia(k.conn, wiersz_id, teraz)
        case TabelaOkna.OKRES_WSPOLNIKA:
            baza.cofnij_decyzje_okresu(k.conn, wiersz_id, powod, teraz)
            baza.wycofaj_wiersz(k.conn, _TABELA_OKNA[tabela], wiersz_id, teraz)
        case TabelaOkna.ULGA | TabelaOkna.ETAT:
            baza.wycofaj_wiersz(k.conn, _TABELA_OKNA[tabela], wiersz_id, teraz)
        case _:
            assert_never(tabela)


def podglad_wycofaj_okno(k: Kontekst, p: WycofajOkno) -> SkutekZapisu:
    _sprawdz_powod(p.powod)
    osoba_id, od, do = _wiersz_okna(k, p.tabela, p.wiersz_id)
    skutek = usluga_zaplata.skutek_zmiany(k, osoba_id, _skutek_od_do(od, do, k.zegar.dzis()))
    return SkutekZapisu(
        id=p.wiersz_id,
        przed=_opis_okna(od, do),
        po="brak wpisu",
        do_korekty=skutek.do_korekty,
        uwagi=(*skutek.uwagi, *_znikajace(k, p.tabela, p.wiersz_id)),
    )


def wycofaj_okno(k: Kontekst, p: WycofajOkno) -> WynikZapisu:
    podglad = podglad_wycofaj_okno(k, p)
    potwierdzenie.sprawdz(k, podglad)
    with _odmowy_bazy(), transakcja(k.conn):
        _wycofaj(k, p.tabela, p.wiersz_id, p.powod)
        dziennik.zapisz(k, _OPERACJA_WYCOFANIA, _TABELA_OKNA[p.tabela], p.wiersz_id, None, p)
    return WynikZapisu(p.wiersz_id, podglad.do_korekty, podglad.uwagi)


def _okres_wspolnika(k: Kontekst, okres_id: int) -> OkresWspolnika:
    okres = baza.wczytaj_okres_wspolnika(k.conn, okres_id)
    if okres is None:
        raise ValueError(f"Okres wspólnika {okres_id} nie istnieje.")
    return okres


def _czynna_decyzja(k: Kontekst, tabela: DecyzjaWspolnika, wiersz_id: int) -> tuple[int, date, bool | TytulSkladek]:
    wiersz = baza.czynna_zmiana(k.conn, _TABELA_DECYZJI[tabela], wiersz_id)
    if wiersz is None:
        raise Odmowa("zus.juz_wycofany", "Ten wpis jest już wycofany.", "Odśwież listę.", pole="wiersz_id")
    okres_id, od, wartosc = wiersz
    match tabela:
        case DecyzjaWspolnika.CHOROBOWA:
            return okres_id, od, int(wartosc) == 1
        case DecyzjaWspolnika.TYTUL:
            return okres_id, od, TytulSkladek(str(wartosc))
        case _:
            assert_never(tabela)


def _opis_decyzji(wartosc: bool | TytulSkladek) -> str:
    match wartosc:
        case bool():
            return "chorobowe" if wartosc else "bez chorobowego"
        case TytulSkladek():
            return f"tytuł {nazwa_tytulu(wartosc)}"


def podglad_cofnij_decyzje(k: Kontekst, p: CofnijDecyzjeWspolnika) -> SkutekZapisu:
    _sprawdz_powod(p.powod)
    okres_id, od, wartosc = _czynna_decyzja(k, p.tabela, p.wiersz_id)
    okres = _okres_wspolnika(k, okres_id)
    skutek = usluga_zaplata.skutek_zmiany(k, okres.osoba_id, _skutek_od_do(od, okres.do, k.zegar.dzis()))
    return SkutekZapisu(
        id=p.wiersz_id,
        przed=_opis_decyzji(wartosc),
        po="wraca poprzednia decyzja",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def cofnij_decyzje(k: Kontekst, p: CofnijDecyzjeWspolnika) -> WynikZapisu:
    podglad = podglad_cofnij_decyzje(k, p)
    potwierdzenie.sprawdz(k, podglad)
    tabela = _TABELA_DECYZJI[p.tabela]
    with _odmowy_bazy(), transakcja(k.conn):
        cofniecie_id = baza.cofnij_zmiane(k.conn, tabela, p.wiersz_id, p.powod, k.zegar.teraz())
        dziennik.zapisz(k, _OPERACJA_COFNIECIA, tabela, cofniecie_id, None, p)
    return WynikZapisu(cofniecie_id, podglad.do_korekty, podglad.uwagi)


def _sprawdz_w_okresie(k: Kontekst, p: WybierzTytul) -> None:
    # Tytuł od miesiąca sprzed okresu albo po jego końcu nie ma czego poprawiać, więc odmowa.
    okres = _okres_wspolnika(k, p.okres_wspolnika_id)
    poczatek = date(okres.od.year, okres.od.month, 1)
    if p.od < poczatek or (okres.do is not None and p.od > okres.do):
        raise Odmowa(
            "zus.tytul_poza_okresem",
            "Ten miesiąc jest poza okresem wspólnika.",
            f"Wybierz miesiąc od {_dzien(poczatek)}."
            if okres.do is None
            else f"Wybierz miesiąc od {_dzien(poczatek)} do {_dzien(okres.do)}.",
            pole="od",
        )


def podglad_wybierz_tytul_wspolnika(k: Kontekst, p: WybierzTytul) -> SkutekZapisu:
    _sprawdz_w_okresie(k, p)
    return usluga_kartoteka.podglad_wybierz_tytul(k, p)


def wybierz_tytul_wspolnika(k: Kontekst, p: WybierzTytul) -> WynikTytulu:
    _sprawdz_w_okresie(k, p)
    wynik = usluga_kartoteka.wybierz_tytul(k, p)
    return WynikTytulu(wynik=wynik, tytul=p.tytul, od=p.od)
