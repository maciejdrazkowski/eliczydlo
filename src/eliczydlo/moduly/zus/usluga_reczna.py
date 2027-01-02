"""Składki wpisane ręcznie: kwota za miesiąc właściciela albo zapłata wspólnika spółki cywilnej, z cofnięciem wpisu.

Kwota ręczna zastępuje obliczenie składek za miesiąc. Zapisy idą tylko przez tę usługę, a SQL siedzi w `baza`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.zus import baza, usluga_tytul, usluga_wplaty, usluga_zaplata
from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki, SkutekZapisu, WynikZapisu
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

_OPERACJA_ZAPISU = "zus.reczna_zapisz"
_OPERACJA_COFNIECIA = "zus.reczna_cofnij"
_TABELA = "skladka_reczna"


@dataclass(frozen=True, slots=True)
class ZapiszSkladkeReczna:
    # Dokładnie jedno z pól: osoba składa się za siebie, wspólnik wpisuje zapłatę za swoją składkę.
    osoba_id: int | None
    wspolnik_id: int | None
    miesiac: Okres
    rodzaj: RodzajSkladki
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class CofnijReczna:
    id: int
    powod: str


@contextmanager
def _odmowy_bazy() -> Iterator[None]:
    # Ograniczenie bazy, np. druga czynna kwota za ten miesiąc, staje się odmową z kodem. Inny błąd idzie dalej.
    try:
        yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _osoba(k: Kontekst, osoba_id: int | None, wspolnik_id: int | None) -> int:
    # Skutek zmiany liczy się po osobie, więc wspólnik idzie przez swoją osobę.
    if osoba_id is not None:
        return osoba_id
    osoba = usluga_osoby.osoba_wspolnika(k, None if wspolnik_id is None else str(wspolnik_id))
    if osoba is None:
        raise Odmowa(
            "zus.brak_osoby",
            "Nie ma takiej osoby w kartotece.",
            "Wybierz wspólnika z listy.",
            pole="wspolnik_id",
        )
    return osoba


def _sprawdz(k: Kontekst, p: ZapiszSkladkeReczna) -> int:
    if (p.osoba_id is None) == (p.wspolnik_id is None):
        raise Odmowa(
            "zus.reczna_czyja",
            "Podaj osobę albo wspólnika, nie oboje.",
            "Wybierz jedno z pól.",
            pole="osoba_id",
        )
    if p.rodzaj is RodzajSkladki.FP_FS:
        raise Odmowa(
            "zus.reczna_fp_fs",
            "Funduszu Pracy i Solidarnościowego nie wpisuje się ręcznie.",
            "Wpisz podstawę FP i FS.",
            pole="rodzaj",
        )
    if p.kwota < 0:
        raise Odmowa(
            "zus.reczna_ujemna",
            "Składka wpisana ręcznie nie może być ujemna.",
            "Wpisz kwotę zero albo więcej.",
            pole="kwota",
        )
    if p.osoba_id is not None and not usluga_tytul.podleganie(k, p.osoba_id, p.miesiac):
        raise Odmowa(
            "zus.reczna_poza_okresem",
            "W tym miesiącu osoba nie ma okresu ubezpieczenia.",
            "Zapisz okres albo wybierz inny miesiąc.",
            pole="miesiac",
        )
    return _osoba(k, p.osoba_id, p.wspolnik_id)


def _wymagany_wpis(k: Kontekst, wpis_id: int) -> baza._SurowaReczna:
    wiersz = baza.czynna_skladka_reczna(k.conn, wpis_id)
    if wiersz is None:
        raise Odmowa(
            "zus.reczna_brak_wpisu",
            "Nie ma czynnego wpisu składki ręcznej o tym numerze.",
            "Wybierz wpis z listy.",
            pole="id",
        )
    return wiersz


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa(
            "zus.reczna_powod_brak",
            "Nie podano powodu cofnięcia.",
            "Wpisz powód cofnięcia.",
            pole="powod",
        )


def _okres(miesiac: str) -> Okres:
    # Miesiąc w bazie to tekst RRRR-MM.
    return Okres.miesiac(int(miesiac[:4]), int(miesiac[5:7]))


def _przed(k: Kontekst, p: ZapiszSkladkeReczna) -> str:
    wartosc = usluga_wplaty.skladka_reczna(
        k, osoba_id=p.osoba_id, wspolnik_id=p.wspolnik_id, miesiac=p.miesiac, rodzaj=p.rodzaj,
    )
    return "brak wpisu" if wartosc is None else f"{kwota_tekst(wartosc)} zł"


def podglad_zapisz_skladke_reczna(k: Kontekst, p: ZapiszSkladkeReczna) -> SkutekZapisu:
    osoba = _sprawdz(k, p)
    skutek = usluga_zaplata.skutek_zmiany(k, osoba, p.miesiac)
    return SkutekZapisu(
        id=None,
        przed=_przed(k, p),
        po=f"{kwota_tekst(p.kwota)} zł",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zapisz_skladke_reczna(k: Kontekst, p: ZapiszSkladkeReczna) -> WynikZapisu:
    podglad = podglad_zapisz_skladke_reczna(k, p)
    potwierdzenie.sprawdz(k, podglad)
    with _odmowy_bazy(), transakcja(k.conn):
        wpis_id = baza.zapisz_skladke_reczna(
            k.conn,
            osoba_id=p.osoba_id,
            wspolnik_id=p.wspolnik_id,
            miesiac=f"{p.miesiac.od:%Y-%m}",
            rodzaj=p.rodzaj.value,
            kwota_gr=na_grosze(p.kwota),
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, _OPERACJA_ZAPISU, _TABELA, wpis_id, None, p)
    return WynikZapisu(wpis_id, podglad.do_korekty, podglad.uwagi)


def podglad_cofnij_reczna(k: Kontekst, p: CofnijReczna) -> SkutekZapisu:
    _sprawdz_powod(p.powod)
    _, osoba_id, wspolnik_id, miesiac, _, kwota_gr = _wymagany_wpis(k, p.id)
    okres = _okres(miesiac)
    skutek = usluga_zaplata.skutek_zmiany(k, _osoba(k, osoba_id, wspolnik_id), okres)
    return SkutekZapisu(
        id=p.id,
        przed=f"{kwota_tekst(z_groszy(kwota_gr))} zł",
        po="brak wpisu",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def cofnij_reczna(k: Kontekst, p: CofnijReczna) -> WynikZapisu:
    podglad = podglad_cofnij_reczna(k, p)
    potwierdzenie.sprawdz(k, podglad)
    with _odmowy_bazy(), transakcja(k.conn):
        wpis_id = baza.cofnij_skladke_reczna(k.conn, p.id, p.powod, k.zegar.teraz())
        dziennik.zapisz(k, _OPERACJA_COFNIECIA, _TABELA, wpis_id, None, p)
    return WynikZapisu(wpis_id, podglad.do_korekty, podglad.uwagi)
