"""Wpisy faktur w ewidencji ryczałtu i wycofanie zapłaty: przykłady FZ1 do FZ4 z opisu kroku.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Dzień programu to 15.07.2027, a faktury są
z 10.06.2026, więc nie są z przyszłości. Tabele faktury i zapłaty tworzą inne kroki, więc test wpisuje same
identyfikatory i wyłącza klucze obce.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu
from eliczydlo.moduly.ryczalt.dane_faktury import FakturaDoEwidencji, KorektaFaktury
from eliczydlo.moduly.ryczalt.usluga import (
    dodaj_przychod,
    przychod_z_faktury,
    wpisy_faktur,
    wycofaj_zaplate_w_transakcji,
    zmniejsz_fakture_w_transakcji,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
DZIEN_FAKTURY = date(2026, 6, 10)
SZEROKO = Okno(date(2026, 1, 1), None)
# Numer NIP z poprawną sumą kontrolną, fikcyjny.
NIP_NABYWCY = "1234563218"

JDG_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    # Klucze obce wyłączone, bo faktura i zapłata są tylko identyfikatorami w tych testach.
    baza.execute("PRAGMA foreign_keys = OFF")
    yield baza
    baza.close()


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=SZEROKO, cechy=JDG_ZWOLNIONY),),
    )
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _faktura(*, faktura_id: int = 1, zaplata_id: int | None = None, kwota: str = "1000") -> FakturaDoEwidencji:
    return FakturaDoEwidencji(
        faktura_id=faktura_id,
        zaplata_id=zaplata_id,
        dzien=DZIEN_FAKTURY,
        numer="FV 1",
        nr_ksef=None,
        kwota=Decimal(kwota),
        nabywca_kraj="PL",
        nabywca_numer=NIP_NABYWCY,
    )


def _poz(punkt: Punkt, kwota: str) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(punkt=punkt, kwota=Decimal(kwota), vat_nalezny=None, powiazany=None)


def _z_faktury(k: Kontekst, f: FakturaDoEwidencji, *pozycje: PozycjaPrzychodu) -> DodajPrzychod:
    return przychod_z_faktury(k, f, tuple(pozycje))


def _korekta(faktura_korygujaca_id: int, kwota: str) -> KorektaFaktury:
    return KorektaFaktury(
        faktura_korygujaca_id=faktura_korygujaca_id,
        faktura_pierwotna_id=1,
        numer="FK 1",
        dzien=DZIEN_FAKTURY,
        kwota=Decimal(kwota),
    )


def _odmowa(funkcja: Callable[[], object]) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        funkcja()
    return blad.value


def test_fz1_wpisy_faktury_dwie_pozycje_w_kolejnosci_zapisu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    dodaj_przychod(k, _z_faktury(k, _faktura(), _poz(Punkt.P5, "600"), _poz(Punkt.P7, "400")))
    wpisy = wpisy_faktur(k, (1,))
    assert [(w.faktura_id, w.kwota) for w in wpisy] == [(1, Decimal("600")), (1, Decimal("400"))]


def test_fz2_korekta_daje_ujemny_wpis_z_id_faktury_korygujacej(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    dodaj_przychod(k, _z_faktury(k, _faktura(faktura_id=1), _poz(Punkt.P5, "1000")))
    with transakcja(conn):
        zmniejsz_fakture_w_transakcji(k, _korekta(faktura_korygujaca_id=2, kwota="100"))
    assert [(w.faktura_id, w.kwota) for w in wpisy_faktur(k, (1,))] == [(1, Decimal("1000"))]
    assert [(w.faktura_id, w.kwota) for w in wpisy_faktur(k, (1, 2))] == [
        (1, Decimal("1000")),
        (2, Decimal("-100")),
    ]


def test_fz3_wycofanie_zaplaty_storno_raz_potem_pusta_krotka(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    dodaj_przychod(k, _z_faktury(k, _faktura(zaplata_id=7, kwota="400"), _poz(Punkt.P5, "400")))
    with transakcja(conn):
        storna = wycofaj_zaplate_w_transakcji(k, 7, "Pomyłka w zapłacie")
    assert len(storna) == 1
    assert wpisy_faktur(k, (1,)) == ()
    with transakcja(conn):
        ponownie = wycofaj_zaplate_w_transakcji(k, 7, "Pomyłka w zapłacie")
    assert ponownie == ()


def test_fz4_wycofanie_zaplaty_z_czynnym_zmniejszeniem_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    dodaj_przychod(k, _z_faktury(k, _faktura(zaplata_id=7, kwota="400"), _poz(Punkt.P5, "400")))
    with transakcja(conn):
        zmniejsz_fakture_w_transakcji(k, _korekta(faktura_korygujaca_id=2, kwota="100"))
    with transakcja(conn):
        blad = _odmowa(lambda: wycofaj_zaplate_w_transakcji(k, 7, "Pomyłka w zapłacie"))
    assert blad.kod == "ryczalt.wpis_ma_zmniejszenia"


def test_wpisy_faktur_bez_faktur_daje_pusta_krotke(conn: sqlite3.Connection) -> None:
    assert wpisy_faktur(_kontekst(conn), ()) == ()
