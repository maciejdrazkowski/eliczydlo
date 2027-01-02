"""Komunikaty ministra o niedostępności i awariach KSeF: zapis, zakończenie, cofnięcie i stan dnia.

SQL jest w `baza.py`. Tutaj są daty, odmowy dla użytkownika i dziennik. Odmowa bazy idzie do `Odmowa`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.faktury import baza
from eliczydlo.moduly.faktury.baza import RodzajKomunikatu, WierszKomunikatu
from eliczydlo.moduly.faktury.dane import StanKsef
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "faktury.komunikat_z_przyszlosci",
    "faktury.komunikat_brak",
    "faktury.koniec_przed_poczatkiem",
    "faktury.komunikat_juz_cofniety",
)


@dataclass(frozen=True, slots=True)
class PokazKomunikaty:
    """Lista komunikatów nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class DodajKomunikat:
    rodzaj: RodzajKomunikatu
    zamieszczono: date
    zakonczono: date | None
    zrodlo: str


@dataclass(frozen=True, slots=True)
class ZakonczKomunikat:
    komunikat_id: int
    zakonczono: date


@dataclass(frozen=True, slots=True)
class CofnijKomunikat:
    komunikat_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ListaKomunikatow:
    wiersze: tuple[WierszKomunikatu, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikKomunikatu:
    # Numer komunikatu jest w polu `id`, bo cofnięcie z operacji dodania bierze go stąd.
    id: int
    zdanie: str


# Kolejność przewagi stanów: awaria całkowita przebija awarię, a ta niedostępność.
_PRZEWAGA: tuple[tuple[RodzajKomunikatu, StanKsef], ...] = (
    (RodzajKomunikatu.AWARIA_CALKOWITA, StanKsef.AWARIA_CALKOWITA),
    (RodzajKomunikatu.AWARIA, StanKsef.AWARIA),
    (RodzajKomunikatu.NIEDOSTEPNOSC, StanKsef.NIEDOSTEPNOSC),
)


def nazwa_rodzaju(rodzaj: RodzajKomunikatu) -> str:
    match rodzaj:
        case RodzajKomunikatu.NIEDOSTEPNOSC:
            return "niedostępność KSeF"
        case RodzajKomunikatu.AWARIA:
            return "awaria KSeF"
        case RodzajKomunikatu.AWARIA_CALKOWITA:
            return "awaria całkowita KSeF"


def czynny_komunikat(k: Kontekst, rodzaj: RodzajKomunikatu, dzien: date) -> WierszKomunikatu | None:
    return baza.czynny_na_dzien(k.conn, rodzaj, dzien)


def _przewazajacy(k: Kontekst, dzien: date) -> tuple[StanKsef, WierszKomunikatu] | None:
    for rodzaj, stan in _PRZEWAGA:
        wiersz = baza.czynny_na_dzien(k.conn, rodzaj, dzien)
        if wiersz is not None:
            return stan, wiersz
    return None


def stan_ksef(k: Kontekst, dzien: date) -> StanKsef:
    przewaga = _przewazajacy(k, dzien)
    return StanKsef.DZIALA if przewaga is None else przewaga[0]


def ostatni_dzien(k: Kontekst, dzien: date) -> bool:
    # Dzień zakończenia komunikatu nadal daje jego stan, więc ostatni dzień to ten, w którym stan się kończy.
    przewaga = _przewazajacy(k, dzien)
    return przewaga is not None and przewaga[1].zakonczono == dzien


def _sprawdz_daty(k: Kontekst, zamieszczono: date, zakonczono: date | None) -> None:
    if zakonczono is None:
        return
    if zakonczono > k.zegar.dzis():
        raise Odmowa(
            "faktury.komunikat_z_przyszlosci",
            "Dzień zakończenia jeszcze nie nadszedł.",
            "Wpisz go, gdy ministerstwo ogłosi zakończenie.",
            pole="zakonczono",
        )
    if zakonczono < zamieszczono:
        raise Odmowa(
            "faktury.koniec_przed_poczatkiem",
            "Awaria kończy się przed swoim początkiem.",
            "Popraw daty z komunikatu.",
            pole="zakonczono",
        )


def _istniejacy(k: Kontekst, komunikat_id: int) -> WierszKomunikatu:
    wiersz = baza.komunikat(k.conn, komunikat_id)
    if wiersz is None:
        raise Odmowa(
            "faktury.komunikat_brak",
            "Nie ma takiego komunikatu.",
            "Odśwież listę komunikatów.",
            pole="komunikat_id",
        )
    return wiersz


@contextmanager
def _odmowy_bazy() -> Iterator[None]:
    # Wyzwalacze bazy zgłaszają odmowę jako błąd integralności, a użytkownik ma dostać `Odmowa`.
    # Błąd bez kodu, np. naruszenie UNIQUE, idzie dalej bez zmiany.
    try:
        yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def pokaz(k: Kontekst, _: PokazKomunikaty) -> ListaKomunikatow:
    wiersze = baza.czynne_komunikaty(k.conn)
    uwagi = tuple(
        f"Komunikat nr {wiersz.id} nie ma dnia zakończenia, więc trwa."
        for wiersz in wiersze
        if wiersz.zakonczono is None
    )
    return ListaKomunikatow(wiersze, uwagi)


def dodaj(k: Kontekst, p: DodajKomunikat) -> WynikKomunikatu:
    _sprawdz_daty(k, p.zamieszczono, p.zakonczono)
    teraz = k.zegar.teraz()
    with transakcja(k.conn), _odmowy_bazy():
        komunikat_id = baza.dodaj_komunikat(k.conn, p.rodzaj, p.zamieszczono, p.zakonczono, p.zrodlo, teraz)
        dziennik.zapisz(k, "faktury.komunikat_dodaj", "ksef_komunikat", komunikat_id, None, p)
    return WynikKomunikatu(
        komunikat_id,
        f"Zapisano komunikat: {nazwa_rodzaju(p.rodzaj)} od {p.zamieszczono.isoformat()}.",
    )


def zakoncz(k: Kontekst, p: ZakonczKomunikat) -> WynikKomunikatu:
    przed = _istniejacy(k, p.komunikat_id)
    _sprawdz_daty(k, przed.zamieszczono, p.zakonczono)
    with transakcja(k.conn), _odmowy_bazy():
        baza.zakoncz_komunikat(k.conn, p.komunikat_id, p.zakonczono)
        po = _istniejacy(k, p.komunikat_id)
        dziennik.zapisz(k, "faktury.komunikat_zakoncz", "ksef_komunikat", p.komunikat_id, przed, po)
    return WynikKomunikatu(p.komunikat_id, f"Komunikat nr {p.komunikat_id} zakończono {p.zakonczono.isoformat()}.")


def _sprawdz_czynny(k: Kontekst, komunikat_id: int) -> None:
    # Cofnięcie zapisuje się jako nowy wiersz z `cofa_id`, a ten numer jest unikalny. Drugie cofnięcie nie przeszłoby
    # z surowym błędem bazy, więc odmowa idzie tutaj, po kodzie tego modułu.
    if all(wiersz.id != komunikat_id for wiersz in baza.czynne_komunikaty(k.conn)):
        raise Odmowa(
            "faktury.komunikat_juz_cofniety",
            "Ten komunikat jest już cofnięty.",
            "Nic nie trzeba cofać.",
            pole="komunikat_id",
        )


def cofnij(k: Kontekst, p: CofnijKomunikat) -> WynikKomunikatu:
    przed = _istniejacy(k, p.komunikat_id)
    _sprawdz_czynny(k, p.komunikat_id)
    teraz = k.zegar.teraz()
    with transakcja(k.conn), _odmowy_bazy():
        cofniecie_id = baza.cofnij_komunikat(k.conn, p.komunikat_id, p.powod, teraz)
        dziennik.zapisz(k, "faktury.komunikat_cofnij", "ksef_komunikat", cofniecie_id, przed, None, powod=p.powod)
    return WynikKomunikatu(p.komunikat_id, f"Cofnięto komunikat nr {p.komunikat_id}.")
