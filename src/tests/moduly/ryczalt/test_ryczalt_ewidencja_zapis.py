"""Ewidencja przychodów ryczałtu (N02-1-13): przykłady E1 do E20 z opisu kroku i ich przyjęcie.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Reguły czyta prawdziwy zbiór przepisów.
Dzień programu to 15.07.2027, a dowody są z pierwszej połowy roku, więc nie są z przyszłości.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu
from eliczydlo.moduly.ryczalt.usluga import dodaj_przychod, dodaj_przychod_w_transakcji
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import BladTransakcji, transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
DATA_DOKUMENTU = date(2027, 6, 15)
NUMER = "FV/1/2027"
SZEROKO = Okno(date(2026, 1, 1), None)

JDG_RYCZALT_CZYNNY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_RYCZALT_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA_KPIR_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA_EWIDENCJA = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY
)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)
SPOLKA_ZOO_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.ZWOLNIONY)

WSPOLNIK_NA_RYCZALCIE = Wspolnik(
    id="wspolnik-1",
    nazwa="Wspólnik fikcyjny",
    udzial_licznik=1,
    udzial_mianownik=1,
    opodatkowanie=Opodatkowanie.RYCZALT,
    okno=SZEROKO,
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _firma(cechy: Cechy, wspolnicy: tuple[Wspolnik, ...] = ()) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=SZEROKO, cechy=cechy),),
        wspolnicy=wspolnicy,
    )


def _kontekst(conn: sqlite3.Connection, firma: Firma) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _wpis(
    *pozycje: PozycjaPrzychodu,
    data: date = DATA_DOKUMENTU,
    zrodlo: ZrodloPrzychodu = ZrodloPrzychodu.DZIALALNOSC,
    bez_kontrahenta: bool | None = None,
    kontrahent_numer: str | None = None,
    korekta_zwiekszajaca: bool = False,
) -> DodajPrzychod:
    return DodajPrzychod(
        data_uzyskania=data,
        numer_dowodu=NUMER,
        zrodlo=zrodlo,
        bez_kontrahenta=bez_kontrahenta,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=kontrahent_numer,
        data_otrzymania=None,
        uwagi=None,
        pozycje=pozycje,
        korekta_zwiekszajaca=korekta_zwiekszajaca,
    )


def _poz(
    punkt: Punkt,
    kwota: str,
    vat: str | None = None,
    powiazany: bool | None = None,
) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(
        punkt=punkt,
        kwota=Decimal(kwota),
        vat_nalezny=None if vat is None else Decimal(vat),
        powiazany=powiazany,
    )


def _wiersze(conn: sqlite3.Connection) -> list[tuple[int, str, str, str]]:
    wiersze: list[tuple[int, str, str, str]] = conn.execute(
        "SELECT kwota_gr, punkt, zrodlo, data_uzyskania FROM ryczalt_przychod ORDER BY id"
    ).fetchall()
    return wiersze


def _odmowa(k: Kontekst, p: DodajPrzychod) -> Odmowa:
    with pytest.raises(Odmowa) as info:
        dodaj_przychod(k, p)
    return info.value


# E1: JDG na ryczałcie, czynna, P5 z kwoty 12 300 i VAT 2 300 daje 10 000 zł, czyli 1 000 000 gr.
def test_e1_wpis_z_kwoty_minus_vat_w_groszach(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    wynik = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "12300", "2300")))
    assert _wiersze(conn) == [(1000000, "5", "dzialalnosc", "2027-06-15")]
    assert wynik.kwota_razem == Decimal("10000")
    assert wynik.miesiac == Okres.miesiac(2027, 6)


# E2: ten sam dowód drugi raz to `ryczalt.dowod_juz_jest`, a drugi wpis nie powstaje.
def test_e2_ten_sam_dowod_drugi_raz_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    dodaj_przychod(k, _wpis(_poz(Punkt.P5, "12300", "2300")))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P5, "12300", "2300")))
    assert odmowa.kod == "ryczalt.dowod_juz_jest"
    assert len(_wiersze(conn)) == 1


# E3: jedna faktura z P5 100 i P7 200 w firmie zwolnionej to dwa wiersze po 10 000 i 20 000 gr, razem 300 zł.
def test_e3_faktura_z_dwoma_punktami_daje_dwa_wiersze(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wynik = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100"), _poz(Punkt.P7, "200")))
    assert len(wynik.wpisy) == 2
    assert [(wiersz[0], wiersz[1]) for wiersz in _wiersze(conn)] == [(10000, "5"), (20000, "7")]
    assert wynik.kwota_razem == Decimal("300")


# E4: JDG na skali z KPiR, najem prywatny 2 000 zł w punkcie 4 niepowiązanym to 200 000 gr, źródło najem.
def test_e4_najem_prywatny_na_skali_zapisuje_kwote_otrzymana(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_SKALA_KPIR_ZWOLNIONY))
    dodaj_przychod(
        k,
        _wpis(_poz(Punkt.P4, "2000", powiazany=False), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    assert _wiersze(conn) == [(200000, "4", "najem_prywatny", "2027-06-15")]


# E5: to samo na skali, ale jako działalność, daje `ryczalt.tylko_najem`.
def test_e5_dzialalnosc_na_skali_daje_tylko_najem(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_SKALA_KPIR_ZWOLNIONY))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P4, "2000", powiazany=False)))
    assert odmowa.kod == "ryczalt.tylko_najem"
    assert _wiersze(conn) == []


# E6: spółka cywilna z ewidencją ryczałtu, P5 100 zł, to jeden wiersz we wspólnej ewidencji.
def test_e6_spolka_cywilna_z_ewidencja_zapisuje_jeden_wiersz(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(SPOLKA_CYWILNA_EWIDENCJA, (WSPOLNIK_NA_RYCZALCIE,)))
    wynik = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100")))
    assert len(wynik.wpisy) == 1
    assert _wiersze(conn) == [(10000, "5", "dzialalnosc", "2027-06-15")]


# E7: najem prywatny w spółce cywilnej to `ryczalt.najem_w_spolce`.
def test_e7_najem_w_spolce_cywilnej_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(SPOLKA_CYWILNA_EWIDENCJA, (WSPOLNIK_NA_RYCZALCIE,)))
    odmowa = _odmowa(
        k,
        _wpis(_poz(Punkt.P4, "2000", powiazany=False), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    assert odmowa.kod == "ryczalt.najem_w_spolce"


# E8: spółka cywilna z KPiR daje `ryczalt.inna_ksiega`, a spółka z o.o. daje `ryczalt.spolka_zoo`.
def test_e8_spolka_cywilna_z_kpir_i_spolka_zoo_odmawiaja(conn: sqlite3.Connection) -> None:
    k_cywilna = _kontekst(conn, _firma(SPOLKA_CYWILNA_KPIR))
    assert _odmowa(k_cywilna, _wpis(_poz(Punkt.P5, "100"))).kod == "ryczalt.inna_ksiega"
    k_zoo = _kontekst(conn, _firma(SPOLKA_ZOO_CIT))
    assert _odmowa(k_zoo, _wpis(_poz(Punkt.P5, "100"))).kod == "ryczalt.spolka_zoo"


# E9: data późniejsza niż dzisiejsza to `ryczalt.data_z_przyszlosci`.
def test_e9_data_z_przyszlosci_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P5, "12300", "2300"), data=date(2027, 7, 16)))
    assert odmowa.kod == "ryczalt.data_z_przyszlosci"
    assert odmowa.pole == "data_uzyskania"


# E10: wpis bez pozycji to `ryczalt.brak_pozycji`.
def test_e10_bez_pozycji_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    assert _odmowa(k, _wpis()).kod == "ryczalt.brak_pozycji"


# E11: zbycie praw i punkt 8 to osobne odmowy, bo zbycie ma własną operację, a punkt 8 własną ewidencję.
def test_e11_zbycie_praw_i_punkt_8_maja_osobne_odmowy(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    assert _odmowa(k, _wpis(_poz(Punkt.ZBYCIE_PRAW, "100", "0"))).kod == "ryczalt.zbycie_osobno"
    assert _odmowa(k, _wpis(_poz(Punkt.P8, "100", "0"))).kod == "ryczalt.punkt8_poza_ewidencja"


# E12: punkt 1b przy niepowiązanym podmiocie to `ryczalt.powiazanie_sprzeczne`.
def test_e12_punkt_1b_niepowiazany_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P1B, "12300", "2300", powiazany=False)))
    assert odmowa.kod == "ryczalt.powiazanie_sprzeczne"
    assert odmowa.pole == "pozycje.0.powiazany"


# E13: punkt 4 w 2027 r. bez odpowiedzi o podmiocie powiązanym to `ryczalt.brak_powiazania`, w polu pozycje.0.powiazany.
def test_e13_punkt_4_w_2027_bez_odpowiedzi_o_powiazaniu_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P4, "2000", "0", powiazany=None)))
    assert odmowa.kod == "ryczalt.brak_powiazania"
    assert odmowa.pole == "pozycje.0.powiazany"


# E14: najem prywatny z podanym VAT to `ryczalt.vat_przy_najmie`.
def test_e14_najem_z_vat_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_SKALA_KPIR_ZWOLNIONY))
    odmowa = _odmowa(
        k,
        _wpis(_poz(Punkt.P4, "2000", "100", powiazany=False), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    assert odmowa.kod == "ryczalt.vat_przy_najmie"
    assert odmowa.pole == "pozycje.0.vat_nalezny"


# E15: przychód z 15.01.2027 wpisany 15.07.2027 zapisuje się z uwagą, że termin minął 22.02.2027.
def test_e15_wpis_po_terminie_zostaje_z_uwaga(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wynik = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100"), data=date(2027, 1, 15)))
    assert wynik.uwagi == ("Wpis jest po terminie, który minął 22.02.2027.",)
    uwagi: list[tuple[str | None]] = conn.execute("SELECT uwagi FROM ryczalt_przychod").fetchall()
    assert uwagi == [("Wpis jest po terminie, który minął 22.02.2027.",)]


# E16: działalność w JDG czynnej bez VAT należnego to `ryczalt.brak_vat`.
def test_e16_brak_vat_przy_czynnej_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P5, "12300")))
    assert odmowa.kod == "ryczalt.brak_vat"
    assert odmowa.pole == "pozycje.0.vat_nalezny"


# E17: korekta zwiększająca z 10.02.2027 w firmie, która od 1.01.2027 jest na skali, wraca do 31.12.2026 i zapisuje
# 50 000 gr. Bez korekty ta sama działalność to `ryczalt.tylko_najem`.
def test_e17_korekta_zwiekszajaca_wraca_do_ostatniego_dnia_ewidencji(conn: sqlite3.Connection) -> None:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2026, 1, 1), date(2026, 12, 31)), cechy=JDG_RYCZALT_ZWOLNIONY),
            OkresCech(okno=Okno(date(2027, 1, 1), None), cechy=JDG_SKALA_KPIR_ZWOLNIONY),
        ),
    )
    k = _kontekst(conn, firma)
    bez_korekty = _odmowa(k, _wpis(_poz(Punkt.P5, "500"), data=date(2027, 2, 10)))
    assert bez_korekty.kod == "ryczalt.tylko_najem"
    wynik = dodaj_przychod(
        k,
        _wpis(_poz(Punkt.P5, "500"), data=date(2027, 2, 10), korekta_zwiekszajaca=True),
    )
    assert wynik.data_uzyskania == date(2026, 12, 31)
    assert _wiersze(conn) == [(50000, "5", "dzialalnosc", "2026-12-31")]


# E18: brak nabywcy z podanym numerem to `ryczalt.nabywca_sprzeczny`.
def test_e18_brak_nabywcy_z_numerem_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    odmowa = _odmowa(
        k,
        _wpis(_poz(Punkt.P5, "12300", "2300"), bez_kontrahenta=True, kontrahent_numer="1234563218"),
    )
    assert odmowa.kod == "ryczalt.nabywca_sprzeczny"
    assert odmowa.pole == "kontrahent_numer"


# E19: wynagrodzenie płatnika w otwartej transakcji: P7 100 zł przy VAT 0 to 10 000 gr w punkcie 7.
def test_e19_wynagrodzenie_platnika_w_otwartej_transakcji(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    with transakcja(conn):
        wynik = dodaj_przychod_w_transakcji(k, _wpis(_poz(Punkt.P7, "100", "0")))
    assert wynik.kwota_razem == Decimal("100")
    assert _wiersze(conn) == [(10000, "7", "dzialalnosc", "2027-06-15")]


# E20: `dodaj_przychod_w_transakcji` bez otwartej transakcji to błąd programu.
def test_e20_dodaj_w_transakcji_bez_transakcji_to_blad_programu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    with pytest.raises(BladTransakcji):
        dodaj_przychod_w_transakcji(k, _wpis(_poz(Punkt.P5, "12300", "2300")))
    assert _wiersze(conn) == []



# Spółka cywilna: dwóch wspólników na ryczałcie z tymi samymi cechami daje ten sam wynik, więc zapis idzie.
def test_spolka_cywilna_dwoch_wspolnikow_na_ryczalcie_z_tym_samym_wynikiem_zapisuje(conn: sqlite3.Connection) -> None:
    drugi = replace(WSPOLNIK_NA_RYCZALCIE, id="wspolnik-2", udzial_licznik=1, udzial_mianownik=2)
    k = _kontekst(conn, _firma(SPOLKA_CYWILNA_EWIDENCJA, (WSPOLNIK_NA_RYCZALCIE, drugi)))
    wynik = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100")))
    assert len(wynik.wpisy) == 1
    assert _wiersze(conn) == [(10000, "5", "dzialalnosc", "2027-06-15")]


# Spółka cywilna: gdy wspólnicy na ryczałcie dają różne cechy, zapis odmawia i nie zapisuje nic.
# Model tego nie tworzy z danych (cechy wspólnika na ryczałcie są stałe), więc różnicę wstrzykuje się tu na metodzie firmy.
def test_spolka_cywilna_rozne_stawki_wspolnikow_odmawia_bez_zapisu(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    oryginalna = Firma.cechy_wspolnika

    def rozne(self: Firma, id: str, dzien: date) -> Cechy:
        if id == "wspolnik-2":
            return Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
        return oryginalna(self, id, dzien)

    monkeypatch.setattr(Firma, "cechy_wspolnika", rozne)
    drugi = replace(WSPOLNIK_NA_RYCZALCIE, id="wspolnik-2", udzial_licznik=1, udzial_mianownik=2)
    k = _kontekst(conn, _firma(SPOLKA_CYWILNA_EWIDENCJA, (WSPOLNIK_NA_RYCZALCIE, drugi)))
    odmowa = _odmowa(k, _wpis(_poz(Punkt.P5, "100")))
    assert odmowa.kod == "ryczalt.wspolnik_wymagany"
    assert _wiersze(conn) == []


# N1: najem prywatny od podmiotu powiązanego w 2027 r. w punkcie 4 odmawia i wskazuje punkt 1b, bez zapisu.
def test_n1_najem_powiazany_punkt_4_w_2027_odmawia_bez_zapisu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    odmowa = _odmowa(
        k,
        _wpis(_poz(Punkt.P4, "50000", powiazany=True), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    assert odmowa.kod == "ryczalt.najem_powiazany_punkt_1b"
    assert _wiersze(conn) == []


# N2: ten sam najem od podmiotu powiązanego w punkcie 1b zapisuje się, a jego kwota nie zużywa limitu punktu 4.
def test_n2_najem_powiazany_punkt_1b_w_2027_zapisuje_sie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    dodaj_przychod(
        k,
        _wpis(_poz(Punkt.P1B, "50000", powiazany=True), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    assert _wiersze(conn) == [(5000000, "1B", "najem_prywatny", "2027-06-15")]


# N3: najem niepowiązany w punkcie 4 w 2027 r. zostaje bez zmian i zapisuje się.
def test_n3_najem_niepowiazany_punkt_4_w_2027_zapisuje_sie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    dodaj_przychod(
        k,
        _wpis(_poz(Punkt.P4, "50000", powiazany=False), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    assert len(_wiersze(conn)) == 1
