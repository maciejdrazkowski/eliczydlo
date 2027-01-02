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
    Pochodzenie,
    PoprawPrzeksztalcenie,
    Przeksztalc,
    Przeksztalcenie,
    ZapiszPochodzenie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import RodzajZdarzenia
from eliczydlo.moduly.rdzen.usluga import (
    cofnij_przeksztalcenie,
    pochodzenie,
    podglad_popraw_przeksztalcenie,
    popraw_przeksztalcenie,
    podglad_przeksztalc,
    przeksztalc,
    przeksztalcenie,
    zapisane_przeksztalcenie,
    zapisz_pochodzenie,
)
from eliczydlo.operacje.rejestr import REJESTR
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

# Obie sumy kontrolne się zgadzają. NIP spółki różni się od NIP-u działalności, jak w prawdziwym przekształceniu.
NIP_JDG = "1234563218"
NIP_SPOLKI = "5260250274"
NIP_DZIALALNOSCI = "1234563218"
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


def test_nip_spolki_zapisuje_sie_przy_zdarzeniu_i_wraca_w_odczycie(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, NIP_SPOLKI))
    (nip_w_bazie,) = conn.execute(
        "SELECT nip_spolki FROM zdarzenie_podmiotu WHERE id = ?", (wynik.zdarzenie_id,)
    ).fetchone()
    assert nip_w_bazie == NIP_SPOLKI
    assert zapisane_przeksztalcenie(k) == Przeksztalcenie(wynik.zdarzenie_id, date(2026, 9, 1), NIP_SPOLKI)


def test_nip_spolki_bez_spolki_zostaje_pusty(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 1))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert zapisane_przeksztalcenie(k) == Przeksztalcenie(wynik.zdarzenie_id, date(2026, 9, 1), None)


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


# Popraw dnia wpisu bez NIP-u spółki przesuwa dzień w obie strony. Wynik: jeden czynny zapis, koniec JDG z nowego dnia.
@pytest.mark.parametrize(
    ("nowy_dzien", "ostatni_jdg"),
    [(date(2026, 8, 31), date(2026, 8, 30)), (date(2026, 9, 1), date(2026, 8, 31)), (date(2026, 9, 2), date(2026, 9, 1))],
    ids=["wczesniej", "ten_sam", "pozniej"],
)
def test_popraw_bez_nip_przesuwa_dzien_w_obie_strony(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection, nowy_dzien: date, ostatni_jdg: date
) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    poprawa = popraw_przeksztalcenie(k, PoprawPrzeksztalcenie(wynik.zdarzenie_id, nowy_dzien, True, "Pomyłka w dacie"))
    assert zapisane_przeksztalcenie(k) == Przeksztalcenie(poprawa.zdarzenie_id, nowy_dzien, None)
    assert dzien_zaprzestania(k) == ostatni_jdg
    assert [z.data for z in zdarzenia(k, RodzajZdarzenia.PRZEKSZTALCENIE)] == [nowy_dzien]


# Popraw z NIP-em spółki przesuwa dzień tylko na późniejszy albo ten sam. NIP przechodzi na nowy dzień,
# a stary dzień zostaje w historii z wartością pustą. Zapis i jego cofnięcie zostają w tabeli zdarzeń.
@pytest.mark.parametrize(
    ("nowy_dzien", "ostatni_jdg"),
    [
        (date(2026, 8, 31), date(2026, 8, 30)),
        (date(2026, 9, 1), date(2026, 8, 31)),
        (date(2026, 9, 2), date(2026, 9, 1)),
    ],
    ids=["wczesniej", "ten_sam", "pozniej"],
)
def test_popraw_z_nip_przesuwa_dzien_w_obie_strony(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection, nowy_dzien: date, ostatni_jdg: date
) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, NIP_SPOLKI))
    poprawa = popraw_przeksztalcenie(k, PoprawPrzeksztalcenie(wynik.zdarzenie_id, nowy_dzien, True, "Przesunięcie"))
    assert zapisane_przeksztalcenie(k) == Przeksztalcenie(poprawa.zdarzenie_id, nowy_dzien, NIP_SPOLKI)
    assert dzien_zaprzestania(k) == ostatni_jdg
    wiersze = conn.execute(
        "SELECT id, cofa_id FROM zdarzenie_podmiotu WHERE rodzaj = 'przeksztalcenie' ORDER BY id"
    ).fetchall()
    assert len(wiersze) == 3
    assert wiersze[1][1] == wynik.zdarzenie_id


def test_popraw_z_nip_na_wczesniejszy_dzien_nie_odmawia(
    przepisy: ZbiorPrzepisow, conn: sqlite3.Connection
) -> None:
    # NIP spółki należy do zdarzenia, więc poprawa dnia na wcześniejszy go nie blokuje.
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, NIP_SPOLKI))
    podglad = podglad_popraw_przeksztalcenie(
        k, PoprawPrzeksztalcenie(wynik.zdarzenie_id, date(2026, 8, 31), True, "Pomyłka")
    )
    assert podglad.zdarzenie_id == 0
    assert zapisane_przeksztalcenie(k) == Przeksztalcenie(wynik.zdarzenie_id, date(2026, 9, 1), NIP_SPOLKI)
    poprawa = popraw_przeksztalcenie(k, PoprawPrzeksztalcenie(wynik.zdarzenie_id, date(2026, 8, 31), True, "Pomyłka"))
    assert zapisane_przeksztalcenie(k) == Przeksztalcenie(poprawa.zdarzenie_id, date(2026, 8, 31), NIP_SPOLKI)
    assert dzien_zaprzestania(k) == date(2026, 8, 30)


# Operacje rejestru: każda z czterech operacji przekształcenia ma ten sam kształt co w opisie.
def test_operacja_zapisz_przez_rejestr(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    op = REJESTR.operacja("rdzen.przeksztalcenie_zapisz")
    assert op.polecenie is Przeksztalc
    assert op.ekran == "/firma/przeksztalcenie"
    assert op.cofa_operacja is not None
    assert op.cofa_operacja.operacja == "rdzen.przeksztalcenie_cofnij"
    assert op.cofa_operacja.pole_polecenia == "zdarzenie_id"
    assert op.cofa_operacja.pole_wyniku == "zdarzenie_id"
    assert op.potwierdzenie is not None
    polecenie = Przeksztalc(date(2026, 9, 1), True, NIP_SPOLKI)
    podglad = op.potwierdzenie.podglad(k, polecenie)
    assert podglad.zdarzenie_id == 0
    assert przeksztalcenie(k) is None
    wynik = op.wykonaj(k, polecenie)
    assert wynik.zdarzenie_id > 0
    assert przeksztalcenie(k) == date(2026, 9, 1)
    assert wynik.ostatni_dzien_jdg == date(2026, 8, 31)


def test_operacja_zapisz_w_spolce_zoo_przez_rejestr_odmawia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(baza_testowa(tmp_path / "zoo.sqlite"), przepisy, SPOLKA_ZOO, date(2026, 9, 3))
    with pytest.raises(Odmowa) as blad:
        REJESTR.operacja("rdzen.przeksztalcenie_zapisz").wykonaj(k, Przeksztalc(date(2026, 9, 1), True, None))
    assert blad.value.kod == "rdzen.przeksztalcenie_tylko_jdg"


def test_operacja_popraw_przez_rejestr_ma_stary_i_nowy_dzien(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, None))
    op = REJESTR.operacja("rdzen.przeksztalcenie_popraw")
    assert op.polecenie is PoprawPrzeksztalcenie
    assert op.cofniecie == "Popraw dzień wpisu jeszcze raz."
    polecenie = PoprawPrzeksztalcenie(wynik.zdarzenie_id, date(2026, 9, 2), True, "Przesunięcie")
    assert op.potwierdzenie is not None
    podglad = op.potwierdzenie.podglad(k, polecenie)
    pytanie = op.potwierdzenie.pytanie(podglad)
    assert "02.09.2026" in pytanie
    assert "Poprzedni dzień wpisu: 01.09.2026." in pytanie
    assert przeksztalcenie(k) == date(2026, 9, 1)
    op.wykonaj(k, polecenie)
    assert przeksztalcenie(k) == date(2026, 9, 2)


def test_operacja_cofnij_przez_rejestr(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    wynik = przeksztalc(k, Przeksztalc(date(2026, 9, 1), True, NIP_SPOLKI))
    op = REJESTR.operacja("rdzen.przeksztalcenie_cofnij")
    assert op.polecenie is CofnijPrzeksztalcenie
    assert op.cofniecie == "Zapisz przekształcenie jeszcze raz."
    assert op.wykonaj(k, CofnijPrzeksztalcenie(wynik.zdarzenie_id, "Pomyłka")) is None
    assert przeksztalcenie(k) is None
    assert dzien_zaprzestania(k) is None


def test_operacja_pochodzenie_przez_rejestr(przepisy: ZbiorPrzepisow, conn: sqlite3.Connection, tmp_path: Path) -> None:
    op = REJESTR.operacja("rdzen.pochodzenie_zapisz")
    assert op.polecenie is ZapiszPochodzenie
    assert op.cofa_operacja is None
    assert op.cofniecie == "Wpisz właściwy NIP jeszcze raz."
    k_zoo = _kontekst(baza_testowa(tmp_path / "zoo.sqlite"), przepisy, SPOLKA_ZOO, date(2026, 9, 3))
    assert op.wykonaj(k_zoo, ZapiszPochodzenie(NIP_DZIALALNOSCI)) == Pochodzenie(NIP_DZIALALNOSCI)
    k_jdg = _kontekst(conn, przepisy, JDG, date(2026, 9, 3))
    with pytest.raises(Odmowa) as blad:
        op.wykonaj(k_jdg, ZapiszPochodzenie(NIP_DZIALALNOSCI))
    assert blad.value.kod == "rdzen.pochodzenie_tylko_spolka"
