"""Testy `podatki.pit36_xml`, `podatki.pit36_dane` i usługi zeznania PIT-36(32).

Oczekiwane kwoty policzone RĘCZNIE z przepisu, nie testowaną funkcją:
* skala 2026 (art. 27 ust. 1): 12 % do 120 000 zł, 32 % powyżej, kwota zmniejszająca
  3 600 zł. Dochód 150 000 zł: 0,12 × 120 000 + 0,32 × 30 000 − 3 600 = 20 400 zł.
* wspólne rozliczenie (art. 6 ust. 2 i poz. 292–296): podstawa 200 000 zł dzielona
  na pół, podatek od 100 000 zł = 0,12 × 100 000 − 3 600 = 8 400 zł, razy dwa =
  16 800 zł (drugi małżonek bez dochodu).
"""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import pit36_dane, pit36_xml, pit36l_xml, profil as podatki_profil
from tests.conftest import zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow

NIP_PODATNIKA = "1122003017"
NIP_MALZONKA = "5260250274"
NS_PIT36 = "{http://crd.gov.pl/wzor/2026/10/13/14405/}"
ROK = 2026


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    zasiej_pit11_bez_wyplat(polaczenie, rok=ROK)
    yield polaczenie
    polaczenie.close()


def _profil_skala(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="2210",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )


def _faktura_kosztowa(conn: sqlite3.Connection, miesiac: str, netto: str, nr: int) -> None:
    """Faktura zakupu zaksięgowana w koszty uzyskania (kol. 15), NIP-y fikcyjne."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', '9990001122', ?, ?, ?, ?, ?, 0.0, ?, 'PLN', 'x.xml')
        """,
        (
            f"{nr:04d}TEST-{miesiac}",
            f"{miesiac}-15",
            f"{miesiac}-15",
            f"{miesiac}-15",
            f"{miesiac}-15",
            netto,
            netto,
        ),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac=miesiac, kolumna_kosztu="15")


def _rok_z_przychodem(conn: sqlite3.Connection, przychod: str, koszty: str = "0") -> None:
    """Pełny rok 2026 z jednym przychodem w styczniu i jednym kosztem: KPiR zamknięty,
    remanenty zerowe (kompletność roku, `waliduj_kompletnosc_roku`)."""
    _profil_skala(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac=f"{ROK}-01",
        data_zdarzenia=date(ROK, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura testowa",
        kwota_netto=Decimal(przychod),
        nip_pracodawcow=[],
    )
    if Decimal(koszty) != 0:
        _faktura_kosztowa(conn, f"{ROK}-01", koszty, 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0"))


def _podatnik() -> pit36_xml.DanePodatnikaP36:
    return pit36_xml.DanePodatnikaP36(
        nip=NIP_PODATNIKA,
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=date(1980, 1, 2),
        adres=pit36_xml.AdresPolski(
            wojewodztwo="mazowieckie",
            powiat="Testowy",
            gmina="Testowo",
            miejscowosc="Testowo",
            kod_pocztowy="00-001",
            nr_domu="1",
            ulica="Testowa",
        ),
        kod_urzedu="2210",
    )


def _malzonek(przychod: str = "0", koszty: str = "0") -> pit36_xml.DaneMalzonkaP36:
    return pit36_xml.DaneMalzonkaP36(
        nip=NIP_MALZONKA,
        imie="Anna",
        nazwisko="Testowa",
        data_urodzenia=date(1982, 3, 4),
        przychod=Decimal(przychod),
        koszty=Decimal(koszty),
        zaliczka_pobrana=Decimal("0"),
    )


def _xml(conn: sqlite3.Connection, malzonek: pit36_xml.DaneMalzonkaP36 | None) -> bytes:
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(conn, ROK, zaliczki, malzonek=malzonek, rok_startu=2026)
    return pit36_xml.buduj_xml(
        obl, _podatnik(), malzonek, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE
    )


def _pozycja(xml: bytes, nazwa: str) -> str:
    korzen = etree.fromstring(xml)
    elementy = korzen.findall(f".//{NS_PIT36}{nazwa}")
    assert len(elementy) == 1, f"{nazwa}: {len(elementy)} wystąpień"
    return elementy[0].text


def test_dochod_150000_daje_podatek_20400_i_plik_przechodzi_xsd(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "150000.00")

    xml = _xml(conn, None)

    assert _pozycja(xml, "P_6") == "1"
    assert _pozycja(xml, "P_292") == "150000.00"
    assert _pozycja(xml, "P_296") == "20400.00"
    assert _pozycja(xml, "P_306") == "20400"
    assert _pozycja(xml, "P_433") == "20400.00"
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}P_435")


def test_wspolne_rozliczenie_200000_i_0_daje_podatek_16800(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "200000.00")

    xml = _xml(conn, _malzonek())

    assert _pozycja(xml, "P_6") == "2"
    assert _pozycja(xml, "P_292") == "200000.00"
    assert _pozycja(xml, "P_295") == "100000"
    assert _pozycja(xml, "P_296") == "16800.00"
    assert _pozycja(xml, "P_306") == "16800"
    assert _pozycja(xml, "P_141") == "0.00"


def test_strata_w_roku_odmawia_zeznania(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "1000.00", koszty="5000.00")

    with pytest.raises(PodatkiError) as blad:
        _xml(conn, None)

    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def test_adres_zapisany_w_bazie_wraca_bez_zmian(conn: sqlite3.Connection):
    adres = _podatnik().adres
    malzonek = _malzonek(przychod="1200.50", koszty="200.00")
    pit36_xml_dane = pit36_dane.DanePitZeznania(adres=adres, malzonek=malzonek)

    pit36_dane.zapisz(conn, ROK, pit36_xml_dane)

    wczytane = pit36_dane.wczytaj(conn, ROK)
    assert wczytane.adres == adres
    assert wczytane.malzonek == malzonek


def test_brak_danych_zeznania_odmawia_z_kodem(conn: sqlite3.Connection):
    with pytest.raises(PodatkiError) as blad:
        pit36_dane.wczytaj(conn, ROK)

    assert blad.value.kod == "podatki.pit36_brak_danych"


def test_zaliczka_malzonka_wieksza_od_podatku_daje_nadplate_w_poz_435(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "200000.00")

    xml = _xml(conn, _malzonek_z_zaliczka("20000"))

    assert _pozycja(xml, "P_306") == "16800"
    assert _pozycja(xml, "P_435") == "3200.00"
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}P_433")


def test_koszty_malzonka_wieksze_od_przychodu_odmawia(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "200000.00")

    with pytest.raises(PodatkiError) as blad:
        _xml(conn, _malzonek(przychod="100.00", koszty="200.00"))

    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def test_zaliczka_malzonka_z_groszami_odmawia(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "200000.00")

    with pytest.raises(PodatkiError) as blad:
        _xml(conn, _malzonek_z_zaliczka("0.50"))

    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def _malzonek_z_zaliczka(zaliczka: str) -> pit36_xml.DaneMalzonkaP36:
    return dataclasses.replace(_malzonek(), zaliczka_pobrana=Decimal(zaliczka))
