"""Przekształcenie JDG w spółkę z o.o.: przykłady 001-004 reguły i testy usługi PR-01 do PR-11 z N10-1-5.

Wartości oczekiwane są przepisane z `N10-cykl-zycia-wspolnicy-1z4.przyklady.md`, sekcja N10-1-5.
Dane są fikcyjne. NIP-y mają poprawną sumę kontrolną, bo program ją sprawdza.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza
from eliczydlo.moduly.rdzen.dane_przeksztalcenie import (
    CofnijPrzeksztalcenie,
    PoprawPrzeksztalcenie,
    Przeksztalc,
    ZapiszPochodzenie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import RodzajZdarzenia
from eliczydlo.moduly.rdzen.usluga import (
    cofnij_przeksztalcenie,
    pochodzenie,
    popraw_przeksztalcenie,
    podglad_przeksztalc,
    przeksztalc,
    przeksztalcenie,
    zapisane_przeksztalcenie,
    zapisz_pochodzenie,
)
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import dzien_zaprzestania
from eliczydlo.moduly.rdzen.usluga_zlozenia import zdarzenia
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.rejestr_firm import WpisFirmy
from eliczydlo.silnik.zegar import WARSAW, Zegar
from eliczydlo.strona.ekrany.przeksztalcenie import ksiegi_spolki
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP_JDG = "1234563218"
NIP_SPOLKI = "1234563218"
NIP_DZIALALNOSCI = "5260250274"
POCZATEK = date(2010, 1, 1)
OD_FIRMY = date(2000, 1, 1)
UWAGA_PO_ZAPISIE = "Zaległości z czasu JDG rozlicz z NIP przedsiębiorcy."
UWAGA_DAWNA = "Skutków podatkowych dla tak dawnej daty program nie sprawdził."

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.ZWOLNIONY
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "przeksztalcenie.sqlite")
    yield polaczenie
    polaczenie.close()


def _dzien(k: Kontekst, dzien: date) -> Kontekst:
    """Kontekst z zegarem ustawionym na godzinę 12 tego dnia, żeby sprawdzić dzisiejszą datę."""
    return replace(k, zegar=Zegar(datetime(dzien.year, dzien.month, dzien.day, 12, tzinfo=WARSAW)))


def _kontekst(conn: sqlite3.Connection, przepisy: ZbiorPrzepisow, cechy: Cechy, dzis: date) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(OD_FIRMY, None), cechy=cechy),),
    )
    k = replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP_JDG, POCZATEK, k.zegar.teraz())
    return _dzien(k, dzis)


# Przykład 001: wpis 1.09.2026, kontynuacja dozwolona.
def test_przyklad_001_wpis_z_kontynuacja_daje_daty_i_prawo(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert wynik.ostatni_dzien_jdg == date(2026, 8, 31)
    assert wynik.pierwszy_dzien_spolki == date(2026, 9, 1)
    assert wynik.prawo_przechodzi is True
    assert wynik.uwagi == (UWAGA_PO_ZAPISIE,)


# PR-01: zapis 001 kończy działalność 31.08.2026 i zapisuje zdarzenie z 1.09.2026.
def test_pr01_zapis_konczy_jdg_i_zapisuje_zdarzenie(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert dzien_zaprzestania(k) == date(2026, 8, 31)
    zapisy = zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE)
    assert [z.data for z in zapisy] == [date(2026, 9, 1)]
    assert zapisy[0].id == wynik.zdarzenie_id


# Przykład 002: ta sama data, kontynuacja niedozwolona.
def test_przyklad_002_kontynuacja_niedozwolona_daje_prawo_fałsz(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), False, None))
    assert wynik.prawo_przechodzi is False


# Przykład 003: spółka cywilna nie ma zapisu przekształcenia.
def test_przyklad_003_spolka_cywilna_odmowa_tylko_jdg(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_CYWILNA, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert blad.value.kod == "rdzen.przeksztalcenie_tylko_jdg"
    with pytest.raises(Odmowa) as podglad:
        podglad_przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert podglad.value.kod == "rdzen.przeksztalcenie_tylko_jdg"


# Przykład 004: spółka z o.o. nie ma zapisu przekształcenia.
def test_przyklad_004_spolka_zoo_odmowa_tylko_jdg(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert blad.value.kod == "rdzen.przeksztalcenie_tylko_jdg"
    assert blad.value.pole is None


# PR-02: wpis 1.03.2025 zapisuje się z uwagą, bez oceny prawa; koniec 28.02.2025.
def test_pr02_wpis_przed_21_04_2026_bez_oceny_prawa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2025, 3, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2025, 3, 1), True, None))
    assert wynik.ostatni_dzien_jdg == date(2025, 2, 28)
    assert wynik.pierwszy_dzien_spolki == date(2025, 3, 1)
    assert wynik.prawo_przechodzi is None
    assert wynik.uwagi == (UWAGA_DAWNA, UWAGA_PO_ZAPISIE)
    assert dzien_zaprzestania(k) == date(2025, 2, 28)


def test_dzien_21_04_2026_jest_pierwszym_z_oceną_prawa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 4, 21))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 4, 21), False, None))
    assert wynik.prawo_przechodzi is False
    assert UWAGA_DAWNA not in wynik.uwagi


def test_dzien_20_04_2026_nie_ma_oceny_prawa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 4, 20))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 4, 20), True, None))
    assert wynik.prawo_przechodzi is None
    assert wynik.uwagi[0] == UWAGA_DAWNA


# PR-03: wpis w dniu początku działalności jest za wcześnie.
def test_pr03_wpis_przed_poczatkiem_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        przeksztalc(k, Przeksztalc(POCZATEK, True, None))
    assert blad.value.kod == "rdzen.przeksztalcenie_przed_poczatkiem"
    assert blad.value.pole == "dzien_wpisu"


# PR-04: cofnięcie zapisu usuwa zdarzenie i koniec działalności.
def test_pr04_cofniecie_usuwa_zdarzenie_i_koniec(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    cofnij_przeksztalcenie(k, CofnijPrzeksztalcenie(wynik.zdarzenie_id, "Pomyłka przy wpisie"))
    assert przeksztalcenie(k) is None
    assert dzien_zaprzestania(k) is None


# PR-05: bez zapisu nie ma dnia przekształcenia.
def test_pr05_bez_zapisu_przeksztalcenie_jest_none(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    assert przeksztalcenie(k) is None
    assert zapisane_przeksztalcenie(k) is None


# PR-06: wpis w przyszłości odmawia, a zegar pokazuje dzień przed wpisem.
def test_pr06_wpis_w_przyszlosci_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 8, 31))
    with pytest.raises(Odmowa) as blad:
        przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert blad.value.kod == "rdzen.przeksztalcenie_w_przyszlosci"
    assert blad.value.pole == "dzien_wpisu"


# PR-07: poprawa 001 na 3.09.2026 z powodem zostawia jeden czynny zapis i koniec 2.09.2026.
def test_pr07_poprawa_zostawia_jeden_czynny_zapis(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    k = _dzien(k, date(2026, 9, 3))
    poprawa = popraw_przeksztalcenie(
        k, PoprawPrzeksztalcenie(wynik.zdarzenie_id, date(2026, 9, 3), True, "Wpis w KRS przesunięty")
    )
    zapisy = zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE)
    assert [z.data for z in zapisy] == [date(2026, 9, 3)]
    assert zapisy[0].id == poprawa.zdarzenie_id
    assert dzien_zaprzestania(k) == date(2026, 9, 2)
    assert poprawa.uwagi[0] == "Poprzedni dzień wpisu: 01.09.2026."


# PR-08: poprawa na dzień przed początkiem odmawia i zostawia zapis 1.09.2026.
def test_pr08_poprawa_przed_poczatkiem_zostawia_stary_zapis(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    k = _dzien(k, date(2026, 9, 3))
    with pytest.raises(Odmowa) as blad:
        popraw_przeksztalcenie(k, PoprawPrzeksztalcenie(wynik.zdarzenie_id, POCZATEK, True, "Za wcześnie"))
    assert blad.value.kod == "rdzen.przeksztalcenie_przed_poczatkiem"
    assert przeksztalcenie(k) == date(2026, 9, 1)
    assert dzien_zaprzestania(k) == date(2026, 8, 31)


# PR-11: cofnięcie bez zapisu odmawia.
def test_pr11_cofniecie_bez_zapisu_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        cofnij_przeksztalcenie(k, CofnijPrzeksztalcenie(999, "Nic nie zapisano"))
    assert blad.value.kod == "rdzen.przeksztalcenia_nie_ma"
    assert blad.value.pole == "zdarzenie_id"


def test_pochodzenie_nip_spolki_zostaje_w_ustawieniu(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, NIP_SPOLKI))
    zapis = zapisane_przeksztalcenie(k)
    assert zapis is not None
    assert zapis.dzien_wpisu == date(2026, 9, 1)
    assert zapis.nip_spolki == NIP_SPOLKI


def test_nip_spolki_bledny_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, "1234567890"))
    assert blad.value.kod == "rdzen.nip_bledny"
    assert blad.value.pole == "nip_spolki"


# PR-10: pochodzenie zapisuje się tylko w spółce z o.o., a w JDG jest odmowa.
def test_pr10_pochodzenie_w_spolce_zoo_zapisane(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO, date(2026, 9, 1))
    zapisane = zapisz_pochodzenie(k, ZapiszPochodzenie(NIP_DZIALALNOSCI))
    assert zapisane.nip_jdg == NIP_DZIALALNOSCI
    assert pochodzenie(k) is not None
    assert pochodzenie(k).nip_jdg == NIP_DZIALALNOSCI


def test_pr10_pochodzenie_w_jdg_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        zapisz_pochodzenie(k, ZapiszPochodzenie(NIP_DZIALALNOSCI))
    assert blad.value.kod == "rdzen.pochodzenie_tylko_spolka"
    assert blad.value.pole == "nip_jdg"


def test_pochodzenie_bledny_nip_odmowa(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO, date(2026, 9, 1))
    with pytest.raises(Odmowa) as blad:
        zapisz_pochodzenie(k, ZapiszPochodzenie("1234567890"))
    assert blad.value.kod == "rdzen.nip_bledny"


def test_pochodzenie_bez_zapisu_jest_none(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, SPOLKA_ZOO, date(2026, 9, 1))
    assert pochodzenie(k) is None


# PR-09: księgi spółki z listy firm albo odsyłacz do założenia z dniem wpisu.
def test_pr09_ksiegi_spolki_z_lista_firm_i_bez_niej() -> None:
    firmy = (WpisFirmy(NIP_SPOLKI, "Spółka testowa", Path("config.toml")),)
    otwarcie, zaloz = ksiegi_spolki(NIP_SPOLKI, date(2026, 9, 1), firmy)
    assert zaloz is None
    assert otwarcie is not None
    assert otwarcie.adres == f"/firmy/{NIP_SPOLKI}/otworz"
    assert otwarcie.przycisk == "Otwórz księgi spółki"
    for nip in (None, NIP_DZIALALNOSCI):
        otwarcie, zaloz = ksiegi_spolki(nip, date(2026, 9, 1), firmy)
        assert otwarcie is None
        assert zaloz is not None
        assert zaloz.etykieta == "Załóż księgi spółki"
        assert zaloz.adres == "/op/rdzen/firma_zaloz?data_rozpoczecia=2026-09-01"
