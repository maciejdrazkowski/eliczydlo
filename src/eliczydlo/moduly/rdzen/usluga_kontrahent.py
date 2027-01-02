"""Usługa kontrahentów: kartoteka podpowiedzi dla faktur i dekretów, wyszukiwanie i wycofanie wpisu.

Zapis otwiera transakcję, sprawdza dane przed nią i pisze dziennik w tej samej transakcji. Odczyty nic nie zapisują.
Kartoteka nie jest źródłem danych nabywcy na fakturze. Numer wpisu się nie zmienia: błędny wpis wycofuje się i dodaje nowy.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager

from eliczydlo.moduly.rdzen import baza_kontrahent
from eliczydlo.moduly.rdzen.dane_kontrahent import (
    DodajKontrahenta,
    Kontrahent,
    ListaKontrahentow,
    PokazKontrahentow,
    PrzywrocKontrahenta,
    TrafienieKontrahenta,
    WycofajKontrahenta,
    ZmienKontrahenta,
    ZnajdzKontrahentow,
)
from eliczydlo.moduly.rdzen.numery import sprawdz_nip
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.nip_bledny",
    "rdzen.kontrahent_kraj",
    "rdzen.kontrahent_brak_numeru",
    "rdzen.kontrahent_zly_numer",
    "rdzen.kontrahent_brak_nazwy",
    "rdzen.kontrahent_juz_jest",
    "rdzen.kontrahent_stan_juz_jest",
    "rdzen.kontrahenta_nie_ma",
)

# Wpis bez numeru ma w identyfikatorze nazwę i adres, a nie numer. Tym znacznikiem odróżnia się go od numeru.
_ZNACZNIK_BEZ_NUMERU = "-BN:"


def kontrahent(k: Kontekst, kontrahent_id: int) -> Kontrahent:
    wiersz = baza_kontrahent.wiersz(k.conn, kontrahent_id)
    if wiersz is None:
        raise _nie_ma()
    return _kontrahent(wiersz)


def kontrahent_po_nip(k: Kontekst, nip: str) -> Kontrahent | None:
    """Szuka także wycofanych, bo dodanie numeru wycofanego kontrahenta ma odmówić ze wskazaniem przywrócenia."""
    wiersz = baza_kontrahent.po_nip(k.conn, nip)
    return None if wiersz is None else _kontrahent(wiersz)


def kontrahent_po_identyfikatorze(k: Kontekst, identyfikator: str) -> Kontrahent | None:
    """Szuka także wycofanych. Spacje znikają, a litery idą na wielkie, więc wpisy bez numeru z małymi literami nie trafią."""
    wiersz = baza_kontrahent.po_identyfikatorze(k.conn, "".join(identyfikator.split()).upper())
    return None if wiersz is None else _kontrahent(wiersz)


def kontrahenci(k: Kontekst, polecenie: PokazKontrahentow) -> ListaKontrahentow:
    wiersze = tuple(_kontrahent(w) for w in baza_kontrahent.wiersze(k.conn, polecenie.z_wycofanymi))
    return ListaKontrahentow(wiersze=wiersze, uwagi=())


def dodaj_kontrahenta(k: Kontekst, p: DodajKontrahenta) -> int:
    with transakcja(k.conn):
        return dodaj_kontrahenta_w_transakcji(k, p)


def dodaj_kontrahenta_w_transakcji(k: Kontekst, p: DodajKontrahenta) -> int:
    """Działa w transakcji wołającego, np. przy imporcie faktur."""
    wymagaj_aktywnej(k.conn, "rdzen.kontrahent_dodaj")
    wartosci = _wartosci_dodania(k, p)
    with _odmowy_z_bazy():
        kontrahent_id = baza_kontrahent.wstaw(k.conn, k.zegar.teraz(), wartosci)
    dziennik.zapisz(k, "rdzen.kontrahent_dodaj", "kontrahent", kontrahent_id, None, kontrahent(k, kontrahent_id))
    return kontrahent_id


def zmien_kontrahenta(k: Kontekst, p: ZmienKontrahenta) -> None:
    # Puste pole nie kasuje zapisanej wartości: formularz ją pokazuje, a gdy nie pokazał, usługa ją zachowuje.
    przed = kontrahent(k, p.id)
    wartosci: dict[str, SqlWartosc] = {
        "nazwa": _tekst(p.nazwa) or przed.nazwa,
        "adres": _tekst(p.adres) or przed.adres,
        "powiazany": _powiazany(przed.powiazany if p.powiazany is None else p.powiazany),
    }
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.kontrahent_zmien")
        with _odmowy_z_bazy():
            baza_kontrahent.zmien(k.conn, p.id, wartosci)
        dziennik.zapisz(k, "rdzen.kontrahent_zmien", "kontrahent", p.id, przed, kontrahent(k, p.id))


def wycofaj_kontrahenta(k: Kontekst, p: WycofajKontrahenta) -> None:
    przed = kontrahent(k, p.id)
    if przed.wycofany:
        raise _stan_juz_jest("Kontrahent jest już wycofany.")
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.kontrahent_wycofaj")
        baza_kontrahent.ustaw_wycofanie(k.conn, p.id, chwila_utc(k.zegar.teraz()))
        dziennik.zapisz(k, "rdzen.kontrahent_wycofaj", "kontrahent", p.id, przed, kontrahent(k, p.id))


def przywroc_kontrahenta(k: Kontekst, p: PrzywrocKontrahenta) -> None:
    przed = kontrahent(k, p.id)
    if not przed.wycofany:
        raise _stan_juz_jest("Kontrahent nie jest wycofany.")
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.kontrahent_przywroc")
        baza_kontrahent.ustaw_wycofanie(k.conn, p.id, None)
        dziennik.zapisz(k, "rdzen.kontrahent_przywroc", "kontrahent", p.id, przed, kontrahent(k, p.id))


def znajdz_kontrahentow(k: Kontekst, p: ZnajdzKontrahentow) -> tuple[TrafienieKontrahenta, ...]:
    """Szuka fragmentu w nazwie i w identyfikatorze niewycofanych. Kolejność: nazwa po uproszczeniu, potem numer wpisu."""
    szukany = _uprosc(p.tekst)
    if not szukany or p.limit <= 0:
        return ()
    trafienia: list[tuple[str, int, TrafienieKontrahenta]] = []
    for wiersz in baza_kontrahent.wiersze(k.conn, z_wycofanymi=False):
        identyfikator = str(wiersz["identyfikator"])
        # Pusta nazwa w kartotece pokazuje się jako identyfikator.
        nazwa = str(wiersz["nazwa"] or identyfikator)
        uproszczona_nazwa = _uprosc(nazwa)
        if szukany not in uproszczona_nazwa and szukany not in _uprosc(identyfikator):
            continue
        trafienie = TrafienieKontrahenta(
            id=int(wiersz["id"]),
            nazwa=nazwa,
            nip=None if wiersz["nip"] is None else str(wiersz["nip"]),
        )
        trafienia.append((uproszczona_nazwa, trafienie.id, trafienie))
    trafienia.sort(key=lambda t: (t[0], t[1]))
    return tuple(trafienie for _, _, trafienie in trafienia[: p.limit])


def _wartosci_dodania(k: Kontekst, p: DodajKontrahenta) -> dict[str, SqlWartosc]:
    kraj = _kraj(p.kraj)
    nip = _tekst(p.nip)
    numer_zagraniczny = _tekst(p.numer_zagraniczny)
    nazwa = _tekst(p.nazwa)
    adres = _tekst(p.adres)
    nip_wpisu: str | None = None
    if p.bez_numeru:
        if nip is not None:
            raise _zly_numer("nip")
        if numer_zagraniczny is not None:
            raise _zly_numer("numer_zagraniczny")
        if nazwa is None:
            raise _brak_nazwy()
        # Ta sama osoba o tej samej nazwie i adresie ma jeden wpis. Nazwa i adres idą małymi literami, z pojedynczymi spacjami.
        identyfikator = f"{kraj}{_ZNACZNIK_BEZ_NUMERU}{_porzadkuj(nazwa)}|{_porzadkuj(adres or '')}"
        pole_juz_jest = "nazwa"
    elif kraj == "PL":
        if numer_zagraniczny is not None:
            raise _zly_numer("numer_zagraniczny")
        if nip is None:
            raise _brak_numeru("nip")
        if not sprawdz_nip(nip):
            raise Odmowa("rdzen.nip_bledny", "Ten NIP jest nieprawidłowy.", "Sprawdź 10 cyfr numeru.", pole="nip")
        nip_wpisu = nip
        identyfikator = f"PL{nip}"
        pole_juz_jest = "nip"
    else:
        if nip is not None:
            raise _zly_numer("nip")
        if numer_zagraniczny is None:
            raise _brak_numeru("numer_zagraniczny")
        identyfikator = kraj + "".join(numer_zagraniczny.split()).upper()
        pole_juz_jest = "numer_zagraniczny"
    if baza_kontrahent.po_identyfikatorze(k.conn, identyfikator) is not None:
        raise _juz_jest(pole_juz_jest)
    return {
        "nip": nip_wpisu,
        "identyfikator": identyfikator,
        "nazwa": nazwa,
        "adres": adres,
        "powiazany": _powiazany(p.powiazany),
    }


def _kontrahent(wiersz: sqlite3.Row) -> Kontrahent:
    identyfikator = str(wiersz["identyfikator"])
    reszta = identyfikator[2:]
    nip = None if wiersz["nip"] is None else str(wiersz["nip"])
    numer = "" if nip is None and reszta.startswith(_ZNACZNIK_BEZ_NUMERU) else reszta
    return Kontrahent(
        id=int(wiersz["id"]),
        nip=nip,
        identyfikator=identyfikator,
        kraj=identyfikator[:2],
        numer=numer,
        nazwa=None if wiersz["nazwa"] is None else str(wiersz["nazwa"]),
        adres=None if wiersz["adres"] is None else str(wiersz["adres"]),
        powiazany=None if wiersz["powiazany"] is None else bool(wiersz["powiazany"]),
        wycofany=wiersz["wycofano"] is not None,
    )


def _kraj(wartosc: str) -> str:
    # Sprawdzane przed zamianą na wielkie litery, bo przy niektórych znakach zmiana wielkości daje dwa znaki.
    surowy = wartosc.strip()
    if len(surowy) != 2 or not surowy.isascii() or not surowy.isalpha():
        raise Odmowa(
            "rdzen.kontrahent_kraj",
            "Kraj to dwie litery, np. PL albo DE.",
            "Popraw kod kraju.",
            pole="kraj",
        )
    return surowy.upper()


def _tekst(wartosc: str | None) -> str | None:
    # Puste pole to NULL, nigdy pusty napis, bo pusty napis wyglądałby jak wpisana wartość.
    if wartosc is None or not wartosc.strip():
        return None
    return wartosc.strip()


def _powiazany(wartosc: bool | None) -> int | None:
    # Brak odpowiedzi to NULL, a nie `false`, bo program nie zgaduje, czy kontrahent jest powiązany.
    return None if wartosc is None else int(wartosc)


def _porzadkuj(tekst: str) -> str:
    return " ".join(tekst.split()).lower()


def _uprosc(tekst: str) -> str:
    # Porównanie bez wielkości liter i polskich znaków: `ł` zamienia się na `l`, a znaki łączące po NFKD znikają.
    bez_litery = tekst.lower().replace("ł", "l")
    rozlozony = unicodedata.normalize("NFKD", bez_litery)
    bez_znakow = "".join(znak for znak in rozlozony if not unicodedata.combining(znak))
    return " ".join(bez_znakow.split())


@contextmanager
def _odmowy_z_bazy() -> Iterator[None]:
    # Wyzwalacze zgłaszają odmowy jako IntegrityError z kodem. Obcy błąd idzie dalej bez zmiany.
    try:
        yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _nie_ma() -> Odmowa:
    return Odmowa(
        "rdzen.kontrahenta_nie_ma",
        "Nie ma kontrahenta o tym numerze.",
        "Wybierz go z listy.",
        pole="id",
    )


def _brak_numeru(pole: str) -> Odmowa:
    return Odmowa(
        "rdzen.kontrahent_brak_numeru",
        "Podaj numer kontrahenta.",
        "Uzupełnij numer.",
        pole=pole,
    )


def _zly_numer(pole: str) -> Odmowa:
    return Odmowa(
        "rdzen.kontrahent_zly_numer",
        "Ten numer nie pasuje do kraju kontrahenta.",
        "Dla PL podaj NIP, dla innego kraju numer zagraniczny, a osobie bez numeru zostaw oba puste.",
        pole=pole,
    )


def _brak_nazwy() -> Odmowa:
    return Odmowa(
        "rdzen.kontrahent_brak_nazwy",
        "Osoba bez numeru musi mieć nazwę, bo z niej powstaje identyfikator.",
        "Wpisz nazwę osoby.",
        pole="nazwa",
    )


def _juz_jest(pole: str) -> Odmowa:
    return Odmowa(
        "rdzen.kontrahent_juz_jest",
        "Kontrahent z tym numerem już jest.",
        "Wybierz go z listy albo przywróć.",
        pole=pole,
    )


def _stan_juz_jest(komunikat: str) -> Odmowa:
    return Odmowa(
        "rdzen.kontrahent_stan_juz_jest",
        komunikat,
        "Wybierz kontrahenta z listy i sprawdź jego stan.",
    )
