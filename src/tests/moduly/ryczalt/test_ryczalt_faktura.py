"""Faktura w ewidencji ryczałtu (N02-1-23): przykłady FA1 do FA18 z opisu kroku i ich przyjęcie.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Dzień programu to 15.07.2027, a faktury są
z 10.06.2026, więc nie są z przyszłości. Tabele faktury i zapłaty dodają kroki N05-1-5 i N17, więc test wpisuje
same identyfikatory i wyłącza klucze obce.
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
from eliczydlo.moduly.ryczalt.dane_poprawki import UzupelnijNabywce
from eliczydlo.moduly.ryczalt.dane_reguly import ZapiszRegule
from eliczydlo.moduly.ryczalt.usluga import (
    dodaj_przychod,
    pozycje_z_kodu,
    propozycja_faktury,
    przychod_z_faktury,
    uzupelnij_nabywce,
    wycofaj_fakture_w_transakcji,
    zapisz_regule,
    zmniejsz_fakture_w_transakcji,
    zostalo_do_wpisania,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.propozycja import GrupaPozycji
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
DZIEN_FAKTURY = date(2026, 6, 10)
SZEROKO = Okno(date(2026, 1, 1), None)
# Numery NIP z poprawną sumą kontrolną, fikcyjne.
NIP_NABYWCY = "1234563218"
NIP_BEZ_REGULY = "9876543210"

JDG_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_CZYNNY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_SKALA_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    # Klucze obce wyłączone, bo faktura i zapłata są tylko identyfikatorami w tym kroku.
    baza.execute("PRAGMA foreign_keys = OFF")
    yield baza
    baza.close()


def _kontekst(conn: sqlite3.Connection, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=SZEROKO, cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _faktura(
    *,
    faktura_id: int = 1,
    zaplata_id: int | None = None,
    dzien: date = DZIEN_FAKTURY,
    numer: str = "FV 1",
    nr_ksef: str | None = None,
    kwota: str = "1000",
    nabywca_numer: str | None = NIP_NABYWCY,
) -> FakturaDoEwidencji:
    return FakturaDoEwidencji(
        faktura_id=faktura_id,
        zaplata_id=zaplata_id,
        dzien=dzien,
        numer=numer,
        nr_ksef=nr_ksef,
        kwota=Decimal(kwota),
        nabywca_kraj=None if nabywca_numer is None else "PL",
        nabywca_numer=nabywca_numer,
    )


def _poz(punkt: Punkt, kwota: str) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(punkt=punkt, kwota=Decimal(kwota), vat_nalezny=None, powiazany=None)


def _reczny(numer: str, kwota: str, *, nr_ksef: str | None = None) -> DodajPrzychod:
    return DodajPrzychod(
        data_uzyskania=DZIEN_FAKTURY,
        numer_dowodu=numer,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        bez_kontrahenta=None,
        nr_ksef=nr_ksef,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=(_poz(Punkt.P5, kwota),),
    )


def _z_faktury(k: Kontekst, f: FakturaDoEwidencji, *pozycje: PozycjaPrzychodu) -> DodajPrzychod:
    return przychod_z_faktury(k, f, tuple(pozycje))


def _regula(
    k: Kontekst, punkt: Punkt, zrodlo: ZrodloPrzychodu, powiazany: bool | None = None, nip: str = NIP_NABYWCY
) -> None:
    zapisz_regule(
        k,
        ZapiszRegule(
            nabywca_kraj="PL",
            nabywca_numer=nip,
            zrodlo=zrodlo,
            punkt=punkt,
            powiazany=powiazany,
        ),
    )


def _wpisy(conn: sqlite3.Connection, faktura_id: int) -> list[tuple[int, int, int | None]]:
    wiersze: list[tuple[int, int, int | None]] = conn.execute(
        "SELECT id, kwota_gr, bez_kontrahenta FROM ryczalt_przychod WHERE faktura_sprzedazy_id = ? "
        "AND rodzaj_zapisu = 'pierwotny' ORDER BY id",
        (faktura_id,),
    ).fetchall()
    return wiersze


def _odmowa(funkcja: Callable[[], object]) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        funkcja()
    return blad.value


def test_fa1_nabywca_z_regula_p5_gotowe(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    _regula(k, Punkt.P5, ZrodloPrzychodu.DZIALALNOSC)
    p = propozycja_faktury(k, _faktura())
    assert p.grupa is GrupaPozycji.GOTOWE
    assert p.kod == "5:dzialalnosc:-"
    assert p.zostalo == Decimal("1000")


def test_fa2_nabywca_bez_reguly_odpowiedz(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    p = propozycja_faktury(k, _faktura(nabywca_numer=NIP_BEZ_REGULY))
    assert p.grupa is GrupaPozycji.ODPOWIEDZ
    assert p.kod is None
    assert p.operacja_reguly == "ryczalt.regula_zapisz"


def test_fa3_regula_p4_bez_powiazania_przed_i_od_2027(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    _regula(k, Punkt.P4, ZrodloPrzychodu.DZIALALNOSC, powiazany=None)
    przed = propozycja_faktury(k, _faktura(dzien=date(2026, 12, 31)))
    assert przed.grupa is GrupaPozycji.GOTOWE
    assert przed.kod == "4:dzialalnosc:-"
    od_2027 = propozycja_faktury(k, _faktura(dzien=date(2027, 1, 1)))
    assert od_2027.grupa is GrupaPozycji.ODPOWIEDZ
    assert od_2027.kod is None


def test_fa4_nabywca_bez_numeru_odpowiedz_z_uwaga(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    p = propozycja_faktury(k, _faktura(nabywca_numer=None))
    assert p.grupa is GrupaPozycji.ODPOWIEDZ
    assert p.operacja_reguly == ""
    assert p.uwagi == ("Uzupełnij kontrahenta przed JPK_EWP",)


def test_fa5_regula_najmu_bez_zaplaty_zablokowane_z_zaplata_gotowe(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    _regula(k, Punkt.P4, ZrodloPrzychodu.NAJEM_PRYWATNY)
    bez = propozycja_faktury(k, _faktura(zaplata_id=None))
    assert bez.grupa is GrupaPozycji.ZABLOKOWANE
    assert bez.powod is not None
    assert bez.powod.kod == "ryczalt.najem_bez_zaplaty"
    z = propozycja_faktury(k, _faktura(zaplata_id=5))
    assert z.grupa is GrupaPozycji.GOTOWE
    assert z.kod == "4:najem_prywatny:-"


def test_fa6_podzial_p5_600_i_p7_400_dwa_wiersze(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj = _z_faktury(k, _faktura(), _poz(Punkt.P5, "600"), _poz(Punkt.P7, "400"))
    wynik = dodaj_przychod(k, dodaj)
    assert len(wynik.wpisy) == 2
    wiersze = _wpisy(conn, 1)
    assert [w[0] for w in wiersze] == list(wynik.wpisy)
    assert sum(w[1] for w in wiersze) == 100000
    assert {w[1] for w in wiersze} == {60000, 40000}


@pytest.mark.parametrize(("p5", "p7"), [("600", "399"), ("600", "401")])
def test_fa7_podzial_niezgodny(conn: sqlite3.Connection, p5: str, p7: str) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    blad = _odmowa(lambda: _z_faktury(k, _faktura(), _poz(Punkt.P5, p5), _poz(Punkt.P7, p7)))
    assert blad.kod == "ryczalt.podzial_niezgodny"


def test_fa8_ta_sama_faktura_z_innym_dowodem_faktura_juz_jest(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _z_faktury(k, _faktura(), _poz(Punkt.P5, "600"), _poz(Punkt.P7, "400")))
    ponownie = replace(_reczny("FV 1/A", "1000"), faktura_sprzedazy_id=1, zaplata_id=None)
    blad = _odmowa(lambda: dodaj_przychod(k, ponownie))
    assert blad.kod == "ryczalt.faktura_juz_jest"


def test_fa9_wpis_reczny_zmniejsza_zostalo(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _reczny("FV 1", "300"))
    assert zostalo_do_wpisania(k, _faktura()) == Decimal("700")
    # Wpis ręczny z numerem KSeF faktury zamyka całą kwotę, nawet bez tego samego numeru dowodu.
    drugi = baza_testowa(tmp_path / "ksef.sqlite")
    drugi.execute("PRAGMA foreign_keys = OFF")
    try:
        k2 = _kontekst(drugi, JDG_ZWOLNIONY)
        dodaj_przychod(k2, _reczny("ZAKUP 1", "1000", nr_ksef="KSEF-1"))
        assert zostalo_do_wpisania(k2, _faktura(nr_ksef="KSEF-1")) == Decimal("0")
    finally:
        drugi.close()


def test_fa10_wycofanie_potem_ponowny_wpis(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _z_faktury(k, _faktura(), _poz(Punkt.P5, "600"), _poz(Punkt.P7, "400")))
    with transakcja(conn):
        storna = wycofaj_fakture_w_transakcji(k, 1, "Pomyłka w fakturze")
    assert len(storna) == 2
    assert zostalo_do_wpisania(k, _faktura()) == Decimal("1000")
    wynik = dodaj_przychod(k, _z_faktury(k, _faktura(), _poz(Punkt.P5, "600"), _poz(Punkt.P7, "400")))
    assert len(wynik.wpisy) == 2


def test_fa11_metoda_kasowa_dwie_zaplaty_z_tym_samym_dowodem(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _z_faktury(k, _faktura(zaplata_id=1, kwota="400"), _poz(Punkt.P5, "400")))
    wynik = dodaj_przychod(k, _z_faktury(k, _faktura(zaplata_id=2, kwota="600"), _poz(Punkt.P5, "600")))
    assert len(wynik.wpisy) == 1
    wiersze = conn.execute(
        "SELECT numer_dowodu FROM ryczalt_przychod WHERE faktura_sprzedazy_id = 1 ORDER BY id"
    ).fetchall()
    assert wiersze == [("FV 1",), ("FV 1",)]


def test_fa12_druga_proba_zaplaty_faktura_juz_jest(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _z_faktury(k, _faktura(zaplata_id=1, kwota="400"), _poz(Punkt.P5, "400")))
    ponownie = replace(_reczny("FV 1", "400"), faktura_sprzedazy_id=1, zaplata_id=1)
    blad = _odmowa(lambda: dodaj_przychod(k, ponownie))
    assert blad.kod == "ryczalt.faktura_juz_jest"


def test_fa13_czynny_vat_netto_1000_vat_nalezny_zero(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_CZYNNY)
    _regula(k, Punkt.P5, ZrodloPrzychodu.DZIALALNOSC)
    dodaj = _z_faktury(k, _faktura(), _poz(Punkt.P5, "1000"))
    assert dodaj.pozycje[0].vat_nalezny == Decimal(0)
    wynik = dodaj_przychod(k, dodaj)
    assert conn.execute("SELECT kwota_gr FROM ryczalt_przychod WHERE id = ?", (wynik.wpisy[0],)).fetchone() == (
        100000,
    )


def test_fa14_korekta_z_jednym_wpisem_albo_z_dwoma(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _z_faktury(k, _faktura(), _poz(Punkt.P5, "1000")))
    korekta = KorektaFaktury(
        faktura_korygujaca_id=2, faktura_pierwotna_id=1, numer="FK 1", dzien=DZIEN_FAKTURY, kwota=Decimal("200")
    )
    with transakcja(conn):
        wynik = zmniejsz_fakture_w_transakcji(k, korekta)
    kwota_gr, numer, faktura = conn.execute(
        "SELECT kwota_gr, numer_dowodu, faktura_sprzedazy_id FROM ryczalt_przychod WHERE id = ?", (wynik.wpisy[0],)
    ).fetchone()
    assert (kwota_gr, numer, faktura) == (-20000, "FK 1", 2)

    drugi = baza_testowa(tmp_path / "dwa_wpisy.sqlite")
    drugi.execute("PRAGMA foreign_keys = OFF")
    try:
        kd = _kontekst(drugi, JDG_ZWOLNIONY)
        dodaj_przychod(kd, _z_faktury(kd, _faktura(), _poz(Punkt.P5, "600"), _poz(Punkt.P7, "400")))
        with transakcja(drugi):
            blad = _odmowa(lambda: zmniejsz_fakture_w_transakcji(kd, korekta))
        assert blad.kod == "ryczalt.korekta_kilka_stawek"
    finally:
        drugi.close()


def test_fa15_wycofanie_faktury_ze_zmniejszeniem_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    dodaj_przychod(k, _z_faktury(k, _faktura(), _poz(Punkt.P5, "1000")))
    korekta = KorektaFaktury(
        faktura_korygujaca_id=2, faktura_pierwotna_id=1, numer="FK 1", dzien=DZIEN_FAKTURY, kwota=Decimal("200")
    )
    with transakcja(conn):
        zmniejsz_fakture_w_transakcji(k, korekta)
    with transakcja(conn):
        blad = _odmowa(lambda: wycofaj_fakture_w_transakcji(k, 1, "Pomyłka"))
    assert blad.kod == "ryczalt.wpis_ma_zmniejszenia"


def test_fa16_korekta_faktury_bez_wpisu_brak_wpisu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    korekta = KorektaFaktury(
        faktura_korygujaca_id=2, faktura_pierwotna_id=1, numer="FK 1", dzien=DZIEN_FAKTURY, kwota=Decimal("200")
    )
    with transakcja(conn):
        blad = _odmowa(lambda: zmniejsz_fakture_w_transakcji(k, korekta))
    assert blad.kod == "ryczalt.brak_wpisu"


def test_fa17_jdg_na_skali_tylko_warianty_najmu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_SKALA_ZWOLNIONY)
    p = propozycja_faktury(k, _faktura(nabywca_numer=NIP_BEZ_REGULY))
    assert {wariant.kod for wariant in p.warianty} == {"4:najem_prywatny:-", "1b:najem_prywatny:tak"}


def test_fa18_nabywca_bez_numeru_uzupelniony_po_zapisie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, JDG_ZWOLNIONY)
    wynik = dodaj_przychod(k, _z_faktury(k, _faktura(nabywca_numer=None), _poz(Punkt.P5, "1000")))
    wpis_id = wynik.wpisy[0]
    assert conn.execute(
        "SELECT bez_kontrahenta, kontrahent_numer FROM ryczalt_przychod WHERE id = ?", (wpis_id,)
    ).fetchone() == (None, None)
    dane = UzupelnijNabywce(wpis_id=wpis_id, kontrahent_kraj="PL", kontrahent_numer=NIP_NABYWCY, nr_ksef=None)
    uzupelnij_nabywce(k, dane)
    assert conn.execute("SELECT kontrahent_numer FROM ryczalt_przychod WHERE id = ?", (wpis_id,)).fetchone() == (
        NIP_NABYWCY,
    )


def test_pozycja_z_kodu_1b_wymaga_podmiotu_powiazanego() -> None:
    (poz,) = pozycje_z_kodu("1b:dzialalnosc:tak", Decimal("500"))
    assert poz.punkt is Punkt.P1B
    assert poz.powiazany is True
    assert poz.kwota == Decimal("500")
