"""Testy `jpk.v7m` — generator JPK_V7M(3).

Waliduje wprost wobec prawdziwej schemy (`JPK_V7M(3)_schemat.xsd`, nie
mock) i sprawdza trzy scenariusze kwot deklaracyjnych z kryteriów
akceptacji (nadwyżka należnego / nadwyżka naliczonego z
przeniesieniem / zerowy), plus determinizm (dwa wywołania z tym samym
`data_wytworzenia` -> bajt w bajt ten sam XML)."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, Podmiot, PozycjaFaktury, ZaliczkaRozliczana
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import raport_kasy
from eliczydlo.uslugi import korekty_vat
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

_XSD_SCIEZKA = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"
#: Kod poprawny WG SCHEMY (istnieje w enumeracji TKodUS) — sentinel do
#: testów kształtu XML, NIE rzeczywisty urząd właściwy dla podatnika
#: (ten jest DO UZUPEŁNIENIA w prawdziwym config.toml, patrz core.config
#: .kod_urzedu_skarbowego).
_KOD_URZEDU_TESTOWY = "0202"


# Bajt w bajt ten fragment `Podmiot1` powstawał przed i ma powstawać
#: dalej. Rozgałęzienie na formę prawną (`OsobaNiefizyczna` dla spółki) jest
#: DOŁOŻENIEM drugiej gałęzi, nie przepisaniem pierwszej — a jedyny sposób,
#: żeby to udowodnić, to porównanie bajtów, nie „testy przechodzą".
_PODMIOT1_JDG_ZLOTY = (
    b'<Podmiot1 rola="Podatnik"><OsobaFizyczna>'
    b"<etd:NIP>1122003017</etd:NIP>"
    b"<etd:ImiePierwsze>Jan</etd:ImiePierwsze>"
    b"<etd:Nazwisko>Kowalski</etd:Nazwisko>"
    b"<etd:DataUrodzenia>1990-01-01</etd:DataUrodzenia>"
    b"<Email>test@example.com</Email>"
    b"</OsobaFizyczna></Podmiot1>"
)


def _zapisz_config(tmp_path: Path) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "kowalski.example Jan Kowalski"
nip = "1122003017"
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Kowalski"
data_urodzenia = "1990-01-01"
email = "test@example.com"

[dzialalnosc]
data_rozpoczecia = 2026-07-14

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "{(REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd").as_posix()}"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(tmp_path / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kwota_przychodu_2024 = "50000.00"
kod_urzedu_skarbowego = "{_KOD_URZEDU_TESTOWY}"
""",
        encoding="utf-8",
    )
    return plik


def _zapisz_config_spolki(
    tmp_path: Path,
    *,
    nazwa: str = "Testowa Spółka sp. z o.o.",
    email: str = "biuro@spolka.example",
) -> Path:
    """Config podmiotu o formie `sp_zoo` — gałąź szablonu z
    `uslugi.inicjacja`: BEZ sekcji `[podatnik]` i BEZ
    `[jpk] kwota_przychodu_2024`.

    Brak tych dwóch jest treścią fixture'u, nie oszczędnością: gdyby
    zostały, test „spółka dostaje OsobaNiefizyczna" przechodziłby także
    wtedy, gdy generator po cichu czyta dalej dane osoby fizycznej."""
    katalog = tmp_path / "spolka"
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "{nazwa}"
nip = "1234563218"
forma_prawna = "sp_zoo"

[spolka]
krs = "0000123456"
kapital_zakladowy = "5000.00"
email = "{email}"

[dzialalnosc]
data_rozpoczecia = 2026-07-14

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "{(REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd").as_posix()}"

[sekrety]
zrodlo = 'dpapi'
katalog = "{(katalog / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kod_urzedu_skarbowego = "{_KOD_URZEDU_TESTOWY}"
""",
        encoding="utf-8",
    )
    return plik


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def cfg_spolki(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config_spolki(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD_SCIEZKA)


_OKRES = "2026-10"


def test_generuj_okres_pusty_zerowy(conn, cfg, walidator):
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert wynik.dane.p_38_podatek_nalezny == Decimal("0")
    assert wynik.dane.p_51_do_zaplaty == Decimal("0")
    assert wynik.dane.p_53_nadwyzka_naliczonego == Decimal("0")
    assert wynik.sciezka_xml.is_file()


def test_deklaracja_xml_w_cudzyslowach_dla_klienta_jpk_web(conn, cfg):
    # Klient JPK_WEB MF odrzuca `<?xml version='1.0' ...?>` jako „błędny format”.
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert wynik.xml_bytes.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')


def test_scenariusz_nadwyzka_naleznego_do_zaplaty(conn, cfg, walidator):
    # Sprzedaż 10000 netto @ 23% = 2300 VAT należny; zakup 1000 netto @
    # 23% = 230 VAT naliczony (pełne odliczenie) -> P_51 = 2300 - 230 = 2070.
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "10000.00", "2300.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert walidator.waliduj(wynik.xml_bytes).ok is True

    assert wynik.dane.p_38_podatek_nalezny == Decimal("2300.00")
    assert wynik.dane.p_48_podatek_naliczony == Decimal("230.00")
    assert wynik.dane.p_51_do_zaplaty == Decimal("2070.00")
    assert wynik.dane.p_53_nadwyzka_naliczonego == Decimal("0")
    assert wynik.dane.p_62_do_przeniesienia == Decimal("0")
    assert b"<P_51>2070</P_51>" in wynik.xml_bytes


def test_scenariusz_nadwyzka_naliczonego_do_przeniesienia(conn, cfg, walidator):
    # Sprzedaż mała (1000 netto @ 23% = 230 VAT należny), zakup duży
    # (10000 netto @ 23% = 2300 VAT naliczony, pełne odliczenie)
    # -> nadwyżka naliczonego 2070, do przeniesienia (brak wniosku o zwrot).
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert walidator.waliduj(wynik.xml_bytes).ok is True

    assert wynik.dane.p_51_do_zaplaty == Decimal("0")
    assert wynik.dane.p_53_nadwyzka_naliczonego == Decimal("2070.00")
    assert wynik.dane.p_62_do_przeniesienia == Decimal("2070.00")
    assert b"<P_62>2070</P_62>" in wynik.xml_bytes


def test_zwrot_nadwyzki_40_dni_idzie_do_p54_i_p560(conn, cfg, walidator):
    # Ten sam zakup co w scenariuszu przeniesienia (P_53 = 2070 zł), ale z wyborem zwrotu
    # na rachunek rozliczeniowy w 40 dni (art. 87 ust. 2 ustawy o VAT): cała nadwyżka idzie
    # do P_54 i oznaczona jest P_560, a P_62 zostaje zerem.
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    f_zakup = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2026-10-10")
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(
        conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0), zwrot_termin="rozliczeniowy-40"
    )
    assert walidator.waliduj(wynik.xml_bytes).ok is True

    assert wynik.dane.p_53_nadwyzka_naliczonego == Decimal("2070.00")
    assert wynik.dane.p_54_zwrot == Decimal("2070.00")
    assert wynik.dane.p_62_do_przeniesienia == Decimal("0")
    assert b"<P_54>2070</P_54>" in wynik.xml_bytes
    assert b"<P_560>1</P_560>" in wynik.xml_bytes
    assert b"<P_62>" not in wynik.xml_bytes


def test_baza_odrzuca_zwrot_spoza_listy_art_87(conn):
    # Termin 15 dni (art. 87 ust. 6d) wymaga warunków, których program nie sprawdza, więc nie
    # jest dopuszczony do zapisu; 40 dni jest dopuszczone.
    kolumny = "okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia"
    wartosci = "'2026-10', 'x.xml', '0', '0', '0', '0', '0', '0'"
    conn.execute(f"INSERT INTO jpk_v7m_deklaracja ({kolumny}, zwrot_termin) VALUES ({wartosci}, 'rozliczeniowy-40')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"INSERT INTO jpk_v7m_deklaracja ({kolumny}, zwrot_termin) VALUES ('2026-11', 'x.xml', '0', '0', '0', '0', '0', '0', 'rozliczeniowy-15')")


def test_narastajaca_nadwyzka_przechodzi_do_kolejnego_okresu_jako_p39(conn, cfg, walidator):
    f_zakup = _dodaj_fakture_zakupu(conn, netto="10000.00", vat="2300.00", data="2026-10-10")
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik_pazdziernik = v7m.generuj(
        conn, cfg, "2026-10", data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0)
    )
    assert wynik_pazdziernik.dane.p_62_do_przeniesienia == Decimal("2300.00")

    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-11-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)
    wynik_listopad = v7m.generuj(
        conn, cfg, "2026-11", data_wytworzenia=datetime(2026, 12, 20, 8, 0, 0)
    )
    assert walidator.waliduj(wynik_listopad.xml_bytes).ok is True
    assert wynik_listopad.dane.p_39_nadwyzka_z_poprzedniej == Decimal("2300.00")
    assert wynik_listopad.dane.p_48_podatek_naliczony == Decimal("2300.00")
    assert wynik_listopad.dane.p_53_nadwyzka_naliczonego == Decimal("2070.00")


def test_p39_po_przejsciu_z_kwartalnej_na_miesieczna_czyta_p62_z_deklaracji_kwartalnej(conn, cfg, walidator):
    # Deklaracja kwartalna za czerwiec niesie P_62 = 10 000 zł. Od lipca podatnik składa miesięczne (art. 99 ust. 4
    # ustawy o VAT), więc za czerwiec nie ma wiersza V7M i P_39 bierze P_62 z JPK_V7K.
    # Ręcznie: P_39 = 10 000 zł; sprzedaż 1 000 zł x 23 % = 230 zł to P_38; P_48 = 10 000 zł; P_51 = 0;
    # P_53 = 10 000 − 230 = 9 770 zł, nadwyżka przechodzi dalej.
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_62_do_przeniesienia) "
        "VALUES ('2026-06', 1, 'JPK_V7K_2026-06.xml', '10000.00')"
    )
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", data="2026-07-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)

    wynik = v7m.generuj(conn, cfg, "2026-07", data_wytworzenia=datetime(2026, 8, 20, 8, 0, 0))

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert wynik.dane.p_39_nadwyzka_z_poprzedniej == Decimal("10000.00")
    assert wynik.dane.p_38_podatek_nalezny == Decimal("230")
    assert wynik.dane.p_53_nadwyzka_naliczonego == Decimal("9770")
    assert b"<P_39>10000</P_39>" in wynik.xml_bytes


def test_zakup_z_ksef_daje_date_wplywu_bez_godziny_i_przechodzi_xsd(conn, cfg, walidator):
    # Faktura Dostawca 100200 (produkcja): 9,75 netto, 2,24 VAT, przyjęta w KSeF
    # 2026-11-04T06:57:34.088427+00:00. generator odmówił JPK za
    # listopad, bo `DataWplywu` dostała chwilę z godziną zamiast dnia.
    f_zakup = _dodaj_fakture_zakupu(
        conn,
        nr_ksef="1122003098-20261104-37F736C000BA-E4",
        netto="9.75",
        vat="2.24",
        data="2026-11-04",
        przyjecie_ksef="2026-11-04T06:57:34.088427+00:00",
    )
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-11", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, "2026-11", data_wytworzenia=datetime(2026, 12, 2, 18, 0, 0))
    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert b"<DataWplywu>2026-11-04</DataWplywu>" in wynik.xml_bytes
    assert b"<K_43>2.24</K_43>" in wynik.xml_bytes
    assert wynik.dane.p_48_podatek_naliczony == Decimal("2")


def test_zakup_bez_prawa_do_odliczenia_pominiety_w_jpk(conn, cfg, walidator):
    f_zakup = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-10-10")
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="brak")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert len(wynik.dane.zakup) == 0
    assert wynik.dane.p_48_podatek_naliczony == Decimal("0")
    assert b"ZakupWiersz" not in wynik.xml_bytes


def test_determinizm_dwa_wywolania_identyczne_bajty(conn, cfg):
    f_sprzedaz = _dodaj_fakture_sprzedazy(conn, data="2026-10-05")
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)

    znacznik = datetime(2026, 11, 20, 8, 0, 0)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik1 = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=znacznik)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik2 = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=znacznik)

    assert wynik1.xml_bytes == wynik2.xml_bytes
    assert wynik1.sciezka_xml.read_bytes() == wynik2.sciezka_xml.read_bytes()


def test_polowka_zlotego_p10_half_up_rozni_sie_od_half_even(conn, cfg, walidator):
    # Wzorzec: dotąd ŻADNA kwota w tym pliku nie
    # była groszowa, więc żaden test nie odróżniał ROUND_HALF_UP (deklarowany
    # w v7m.py, art. 63 Ordynacji podatkowej) od ROUND_HALF_EVEN ("bankier's
    # rounding"). Sprzedaż "zw" 0,50 zł netto (jedyna pozycja -> K_10=0,50) to
    # najprostszy możliwy przypadek połówki złotego z PARZYSTĄ częścią całkowitą
    # (0) — tu oba tryby się rozchodzą: HALF_UP daje 1 (zawsze "w górę" od
    # połówki), HALF_EVEN dałby 0 (0 jest parzyste, więc zostaje). Ten test
    # jest bezpośrednim celem dowodu mutacyjnego MUTACJA-DOWOD.
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("zw", "0.50", "0.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert walidator.waliduj(wynik.xml_bytes).ok is True

    # K_10 (Ewidencja) to kwota groszowa ŹRÓDŁOWA, nierounded — nie przechodzi
    # przez _zaokr_pln w ogóle, więc musi zostać 0,50 bez względu na tryb
    # zaokrąglenia P_xx.
    assert wynik.dane.k_10 == Decimal("0.50")
    assert b"<K_10>0.50</K_10>" in wynik.xml_bytes
    # P_10 (Deklaracja) jest zaokrąglane do pełnego złotego -> HALF_UP z 0,50
    # daje 1. Pod ROUND_HALF_EVEN dałoby 0 (0 jest parzyste).
    assert b"<P_10>1</P_10>" in wynik.xml_bytes


def test_raport_kasy_zw_i_0_procent_wchodza_do_p10_p13_i_k10_k13(conn, cfg, walidator):
    # RO zw 1000,00 zł (bez podatku) idzie do K_10 i P_10; RO 0 % 500,00 zł do K_13 i P_13. Bez K_19/K_20 i P_19.
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 10, 5), stawka="zw", brutto=Decimal("1000.00"))
    )
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 10, 6), stawka="0", brutto=Decimal("500.00"))
    )
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))

    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    xml = wynik.xml_bytes
    assert b"<K_10>1000.00</K_10>" in xml
    assert b"<K_13>500.00</K_13>" in xml
    assert b"<P_10>1000</P_10>" in xml
    assert b"<P_13>500</P_13>" in xml
    assert b"<K_20>" not in xml
    assert b"<P_19>" not in xml
    assert wynik.dane.p_37_suma_podstaw == Decimal("1500")


def test_polowki_grosza_pola_laczne_sa_suma_zaokraglonych_pol(conn, cfg, walidator):
    # Każde pole P_xx odpowiadające K_xx to HALF_UP groszowej sumy ewidencji,
    # a pola łączne P_37, P_38, P_48 to „Suma kwot z P_...” (XSD i broszura MF
    # „JPK_VAT z deklaracją” 2026, tabela pozycji szczegółowych), czyli suma
    # już zaokrąglonych pól; wcześniej program liczył je odwrotnie. Jedna faktura
    # sprzedaży z pięcioma pozycjami (po jednej na każdą stawkę), każda z
    # kwotą kończącą się dokładnie na połówce grosza/złotego, tak by K_10,
    # K_13, K_15..K_20 wszystkie miały PARZYSTĄ część całkowitą — HALF_UP
    # rozjeżdża się z HALF_EVEN na każdym z nich niezależnie. Jedna faktura
    # zakupu (zwykła, nie środek trwały) dokłada K_42/K_43 z tym samym
    # wzorcem, żeby dowieść to samo dla P_48.
    f_sprzedaz = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/1",
        data="2026-10-05",
        pozycje=(
            ("zw", "0.50", "0.00"),
            ("0", "2.50", "0.00"),
            ("5", "4.50", "6.50"),
            ("8", "8.50", "10.50"),
            ("23", "12.50", "14.50"),
        ),
    )
    f_zakup = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="16.50", data="2026-10-10")
    rv.zasilanie_sprzedaz(conn, f_sprzedaz)
    rv.zasilanie_zakup(conn, f_zakup, prawo_do_odliczenia="pelne")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert walidator.waliduj(wynik.xml_bytes).ok is True
    xml = wynik.xml_bytes

    # --- Ewidencja: K_xx to kwoty źródłowe (2 miejsca po przecinku),
    # nierounded — muszą zostać bajt w bajt takie, jak wpisane.
    assert b"<K_10>0.50</K_10>" in xml
    assert b"<K_13>2.50</K_13>" in xml
    assert b"<K_15>4.50</K_15>" in xml
    assert b"<K_16>6.50</K_16>" in xml
    assert b"<K_17>8.50</K_17>" in xml
    assert b"<K_18>10.50</K_18>" in xml
    assert b"<K_19>12.50</K_19>" in xml
    assert b"<K_20>14.50</K_20>" in xml
    assert b"<K_42>1000.00</K_42>" in xml
    assert b"<K_43>16.50</K_43>" in xml

    # --- Deklaracja: każde P_xx = HALF_UP(K_xx źródłowe) do pełnego złotego.
    # Każda z ośmiu kwot niżej ma parzystą część całkowitą + 0,50 -> pod
    # ROUND_HALF_EVEN każda z nich wyszłaby o 1 mniej (patrz dowód
    # mutacyjny MUTACJA-DOWOD).
    assert b"<P_10>1</P_10>" in xml  # HALF_UP(0.50); HALF_EVEN dałoby 0
    assert b"<P_13>3</P_13>" in xml  # HALF_UP(2.50); HALF_EVEN dałoby 2
    assert b"<P_15>5</P_15>" in xml  # HALF_UP(4.50); HALF_EVEN dałoby 4
    assert b"<P_16>7</P_16>" in xml  # HALF_UP(6.50); HALF_EVEN dałoby 6
    assert b"<P_17>9</P_17>" in xml  # HALF_UP(8.50); HALF_EVEN dałoby 8
    assert b"<P_18>11</P_18>" in xml  # HALF_UP(10.50); HALF_EVEN dałoby 10
    assert b"<P_19>13</P_19>" in xml  # HALF_UP(12.50); HALF_EVEN dałoby 12
    assert b"<P_20>15</P_20>" in xml  # HALF_UP(14.50); HALF_EVEN dałoby 14
    assert b"<P_42>1000</P_42>" in xml  # kwota całkowita, bez ambiwalencji
    assert b"<P_43>17</P_43>" in xml  # HALF_UP(16.50); HALF_EVEN dałoby 16

    # --- P_37 = P_10+P_13+P_15+P_17+P_19 = 1+3+5+9+13 = 31. Zaokrąglenie
    # groszowej sumy ewidencji (28.50) dałoby 29.
    assert wynik.dane.p_37_suma_podstaw == Decimal("31")
    assert b"<P_37>31</P_37>" in xml

    # --- P_38 = P_16+P_18+P_20 = 7+11+15 = 33. Groszowa suma ewidencji
    # (PodatekNalezny 31.50) zostaje w SprzedazCtrl, zaokrąglona dałaby 32.
    assert wynik.dane.p_38_podatek_nalezny == Decimal("33")
    assert b"<P_38>33</P_38>" in xml
    assert b"<PodatekNalezny>31.50</PodatekNalezny>" in xml

    # --- P_48 = P_39(0) + P_41(0) + P_43(17) = 17; HALF_EVEN dałoby 16.
    assert wynik.dane.p_48_podatek_naliczony == Decimal("17")
    assert b"<P_48>17</P_48>" in xml

    # --- P_51 = P_38 - P_48 = 33 - 17 = 16 (z groszowych sum byłoby 15).
    assert wynik.dane.p_51_do_zaplaty == Decimal("16")
    assert b"<P_51>16</P_51>" in xml


def test_golden_jpk_2026_11_p51_to_roznica_pol_p38_i_p48(conn, cfg, walidator):
    # Listopad 2026: FV/2026/4 i FV/2026/5
    # po 1500 + 345, import usług Dostawca Beta (K_27/K_28) i Dostawca Alfa (K_29/K_30),
    # zakup Dostawca z KSeF. Program wypisał P_38 1226, P_48 539 i P_51 688, choć
    # 1226 - 539 = 687, i P_37 5332 przy polach 3000 + 100 + 2232 = 5332.
    sprzedaz = [("FV/2026/4", "1500.00", "345.00"), ("FV/2026/5", "1500.00", "345.00")]
    for numer, netto, vat in sprzedaz:
        rv.zasilanie_sprzedaz(
            conn,
            _dodaj_fakture_sprzedazy(conn, numer=numer, data="2026-11-05", pozycje=(("23", netto, vat),)),
        )
    import_uslug = [
        ("k_27", "k_28", "19.63", "4.51"),
        ("k_29", "k_30", "39.39", "9.06"),
        ("k_27", "k_28", "19.66", "4.52"),
        ("k_27", "k_28", "19.66", "4.52"),
        ("k_29", "k_30", "730.89", "168.10"),
        ("k_29", "k_30", "730.89", "168.10"),
        ("k_29", "k_30", "730.89", "168.10"),
        ("k_27", "k_28", "20.41", "4.69"),
        ("k_27", "k_28", "20.38", "4.69"),
    ]
    zakup = [("9.75", "2.24")] + [(netto, vat) for _, _, netto, vat in import_uslug]
    dane = jpk_dane.DaneOkresuJPK(
        okres="2026-11",
        sprzedaz=tuple(
            jpk_dane.WierszSprzedazy(
                lp=i, nr_kontrahenta="x", nazwa_kontrahenta="x", dowod_sprzedazy=f"S{i}",
                data_wystawienia="2026-11-05", data_sprzedazy=None, nr_ksef=None,
                typ_dokumentu=None, gtu=(), tp=False, kwoty=kwoty, znacznik="BFK",
            )
            for i, kwoty in enumerate(
                [{"k_19": Decimal(n), "k_20": Decimal(v)} for _, n, v in sprzedaz]
                + [{kn: Decimal(n), kv: Decimal(v)} for kn, kv, n, v in import_uslug],
                start=1,
            )
        ),
        zakup=tuple(
            jpk_dane.WierszZakupu(
                lp=i, nr_dostawcy=None, nazwa_dostawcy="x", dowod_zakupu=f"Z{i}",
                data_zakupu="2026-11-04", data_wplywu=None, nr_ksef=None, dokument_zakupu=None,
                imp=False, srodek_trwaly=False, kwoty={"k_42": Decimal(n), "k_43": Decimal(v)},
                znacznik="BFK",
            )
            for i, (n, v) in enumerate(zakup, start=1)
        ),
        p_39_nadwyzka_z_poprzedniej=Decimal("0"),
    )
    assert dane.podatek_nalezny == Decimal("1226.29")
    assert dane.podatek_naliczony == Decimal("538.53")
    assert dane.p_37_suma_podstaw == Decimal("5332")  # 3000 + 100 + 2232
    assert dane.p_38_podatek_nalezny == Decimal("1226")  # 690 + 23 + 513
    assert dane.p_48_podatek_naliczony == Decimal("539")  # K_43 538.53
    assert dane.p_51_do_zaplaty == Decimal("687")
    assert dane.p_51_do_zaplaty == dane.p_38_podatek_nalezny - dane.p_48_podatek_naliczony


def test_brak_kodu_urzedu_rzuca_konfiguracja_error(conn, tmp_path):
    plik = tmp_path / "config.toml"
    plik.write_text(
        """
[baza]
migracja_przy_starcie = true

[harmonogram]
system = 'schtasks'

[firma]
nazwa = "x"
nip = "1122003017"
forma_prawna = "jdg"
[podatnik]
imie = "Jan"
nazwisko = "Kowalski"
data_urodzenia = "1990-01-01"
email = "test@example.com"
[dzialalnosc]
data_rozpoczecia = 2026-07-14
[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "src/eliczydlo/core/schematy_xsd"
[sekrety]
zrodlo = 'dpapi'
katalog = "sekrety"
[ksef]
srodowisko_domyslne = "test"
[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"
[jpk]
kwota_przychodu_2024 = "1"
""",
        encoding="utf-8",
    )
    cfg_bez_urzedu = core_config.wczytaj(sciezka_config=plik)
    with pytest.raises(KonfiguracjaError, match="kod_urzedu_skarbowego"):
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7m.generuj(conn, cfg_bez_urzedu, _OKRES, data_wytworzenia=datetime(2026, 11, 20))


# --- druga gałąź `Podmiot1` — podmiot niebędący osobą fizyczną ---
# Schema od zawsze miała tu `xsd:choice`; do
# Wcześniej generator znał tylko jedną z dwóch gałęzi.


def test_spolka_dostaje_podmiot1_osoba_niefizyczna_z_pelna_nazwa(
    conn, cfg_spolki, walidator
):
    """Cały w jednym teście: forma prawna `sp_zoo` ma dać
    `OsobaNiefizyczna` z pełną nazwą, a NIE `OsobaFizyczna` — i plik ma
    przejść walidację wobec prawdziwej schemy, nie wobec atrapy."""
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(
        conn, cfg_spolki, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0)
    )

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert b"<OsobaNiefizyczna>" in wynik.xml_bytes
    # Negatyw jest tu równie ważny jak pozytyw: `xsd:choice` znaczy JEDNA
    # z dwóch gałęzi, więc obecność obu byłaby błędem, którego sama
    # obecność `OsobaNiefizyczna` by nie wykryła.
    assert b"<OsobaFizyczna>" not in wynik.xml_bytes
    assert "Testowa Spółka sp. z o.o.".encode("utf-8") in wynik.xml_bytes
    # Trzy pola osoby fizycznej znikają razem z gałęzią — nie zostają
    # puste, nie zostają z wartością zastępczą.
    assert b"ImiePierwsze" not in wynik.xml_bytes
    assert b"Nazwisko" not in wynik.xml_bytes
    assert b"DataUrodzenia" not in wynik.xml_bytes


def test_osoba_niefizyczna_ma_nip_i_pelna_nazwe_w_domyslnej_przestrzeni(
    conn, cfg_spolki, walidator
):
    """Pomiar, nie analogia: elementy gałęzi `OsobaNiefizyczna` są
    kwalifikowane przestrzenią DOMYŚLNĄ dokumentu, a nie `etd` — bo ich
    typ bazowy (`TIdentyfikatorOsobyNiefizycznej`) jest zadeklarowany
    lokalnie w `JPK_V7M(3)_schemat.xsd`, a nie w importowanej schemie
    `etd` (inaczej niż `TIdentyfikatorOsobyFizycznej2`).

    Test sprawdza to dwustronnie — samo „waliduje się" nie odróżniłoby
    poprawnego XML-a od takiego, w którym walidator przymyka oko: druga
    połowa bierze wygenerowany dokument, przepina `NIP` i `PelnaNazwa` do
    przestrzeni `etd` (dokładnie ten odruch, który podpowiada gałąź osoby
    fizycznej wyżej) i żąda, żeby schema go ODRZUCIŁA.

    MUTACJA-DOWOD (zastosowana i zmierzona): celem są dwie linie
    `_el(osoba, "NIP", ...)` / `_el(osoba, "PelnaNazwa", ...)` w
    `jpk.v7m._podmiot1_osoba_niefizyczna`. Dopisanie im prefiksu
    `f"{{{_NS_ETD}}}"` — czyli popełnienie dokładnie tego odruchu —
    czerwieni ten test oraz
    `test_spolka_dostaje_podmiot1_osoba_niefizyczna_z_pelna_nazwa`, i tylko
    je (2 failed / 39 passed w `test_jpk_v7m.py` + `test_jpk_bramka.py` +
    `test_uslugi_jpk.py`). Dokument JDG nie drga, bo jego gałąź prefiksu
    `etd` używa poprawnie."""
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(
        conn, cfg_spolki, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0)
    )
    assert b"<NIP>1234563218</NIP>" in wynik.xml_bytes
    assert b"<etd:NIP>" not in wynik.xml_bytes
    assert b"<etd:PelnaNazwa>" not in wynik.xml_bytes

    ns_glowna = "http://crd.gov.pl/wzor/2025/12/19/14090/"
    ns_etd = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
    drzewo = etree.fromstring(wynik.xml_bytes)
    osoba = drzewo.find(f".//{{{ns_glowna}}}OsobaNiefizyczna")
    assert osoba is not None
    for nazwa in ("NIP", "PelnaNazwa"):
        element = osoba.find(f"{{{ns_glowna}}}{nazwa}")
        assert element is not None, f"{nazwa} nie jest w domyślnej przestrzeni nazw"
        element.tag = f"{{{ns_etd}}}{nazwa}"
    z_prefiksem_etd = etree.tostring(drzewo, xml_declaration=True, encoding="UTF-8")

    assert walidator.waliduj(z_prefiksem_etd).ok is False, (
        "schema przyjęła NIP/PelnaNazwa z prefiksem etd — wtedy ten test "
        "niczego nie dowodzi o wyborze przestrzeni nazw w generatorze"
    )


def test_jdg_niezmieniona_bajt_w_bajt_po_dolozeniu_galezi_spolki(conn, cfg):
    """Test REGRESYJNY, świadomie napisany na bajtach.

    Rozgałęzienie na formę prawną wolno dołożyć wyłącznie tak, żeby
    dokument osoby fizycznej nie drgnął — deklaracja różniąca się od
    poprzedniej choćby przestrzenią nazw jest deklaracją, o której nikt
    nie wie, czy przejdzie przez bramkę."""
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))
    assert _PODMIOT1_JDG_ZLOTY in wynik.xml_bytes


def test_spolka_bez_emaila_odmawia_zamiast_wypuscic_plik_bez_obowiazkowego_pola(
    conn, tmp_path
):
    """`Email` jest w schemie OBOWIĄZKOWY w obu gałęziach `Podmiot1`.

    zasada programu: brak to odmowa z instrukcją, nie puste pole. Plik bez
    `Email` nie przeszedłby walidacji XSD i tak — ale komunikat byłby
    wtedy komunikatem walidatora o naruszeniu schemy, a nie zdaniem
    mówiącym właścicielowi, co ma wpisać i gdzie."""
    cfg_bez_emaila = core_config.wczytaj(
        sciezka_config=_zapisz_config_spolki(tmp_path, email="")
    )
    with pytest.raises(KonfiguracjaError, match=r"\[spolka\] email"):
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7m.generuj(conn, cfg_bez_emaila, _OKRES, data_wytworzenia=datetime(2026, 11, 20))


def test_spolka_bez_nazwy_odmawia_zamiast_pustej_pelnej_nazwy(conn, tmp_path):
    """`PelnaNazwa` ma w schemie `minLength = 1` — pusta nazwa daje plik
    odrzucany przez bramkę, a odrzucona deklaracja jest traktowana jak
    niezłożona."""
    cfg_bez_nazwy = core_config.wczytaj(
        sciezka_config=_zapisz_config_spolki(tmp_path, nazwa="")
    )
    with pytest.raises(KonfiguracjaError, match=r"\[firma\] nazwa"):
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7m.generuj(conn, cfg_bez_nazwy, _OKRES, data_wytworzenia=datetime(2026, 11, 20))


def test_config_bez_formy_prawnej_odmawia_zamiast_zgadnac_osobe_fizyczna(conn, tmp_path):
    """Decyzja przeniesiona na generator: plik bez `[firma]
    forma_prawna` nie dostaje domyślnej gałęzi JDG.

    Domyślnik byłby tu szczególnie kosztowny, bo wygląda niewinnie:
    dziewięć na dziesięć konfiguracji faktycznie opisuje JDG, więc
    zgadywanie działałoby aż do pierwszej spółki — która dostałaby
    deklarację z cudzym imieniem i nazwiskiem w nagłówku.

    MUTACJA-DOWOD (zastosowana i zmierzona): celem jest
    `forma_prawna = cfg.forma_prawna` w `jpk.v7m.generuj`. Zastąpienie go
    cichym `cfg.dane_surowe.get("firma", {}).get("forma_prawna", "jdg")`
    czerwieni WYŁĄCZNIE ten test (1 failed / 40 passed) — reszta pliku
    podaje formę jawnie, więc nie zauważyłaby domyślnika."""
    plik = tmp_path / "config.toml"
    tresc = _zapisz_config(tmp_path).read_text(encoding="utf-8")
    plik.write_text(tresc.replace('forma_prawna = "jdg"\n', ""), encoding="utf-8")

    cfg_bez_formy = core_config.wczytaj(sciezka_config=plik)
    with pytest.raises(KonfiguracjaError, match="forma_prawna"):
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7m.generuj(conn, cfg_bez_formy, _OKRES, data_wytworzenia=datetime(2026, 11, 20))


_ZAMOWIENIE_JPK = (
    PozycjaFaktury(
        nazwa="Projekt instalacji", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("3000.00"), stawka_vat="23"
    ),
)
# Zaliczka 1230,00 zł brutto przy 23%: wzór art. 106f ust. 1 pkt 3 daje netto 1000,00 i VAT 230,00.
_ZALICZKA_JPK = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 3, 10))
_NR_KSEF_ZAL_JPK = "1234563218-20260310-ABCDEF123456-AB"


def _podmiot_jpk(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _zal_jpk(data_wystawienia: date) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="ZAL/2026/1",
        data_wystawienia=data_wystawienia,
        data_sprzedazy=_ZALICZKA_JPK.data_otrzymania,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot_jpk("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot_jpk("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE_JPK,
        zaliczka=_ZALICZKA_JPK,
    )


def _roz_jpk() -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer="ROZ/2026/1",
        data_wystawienia=date(2026, 4, 30),
        data_sprzedazy=date(2026, 4, 30),
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot_jpk("1234563218", "Sprzedawca Testowy"),
        nabywca=_podmiot_jpk("1111111111", "Nabywca Testowy"),
        tryb_vat="vat",
        pozycje=_ZAMOWIENIE_JPK,
        rozliczone_zaliczki=(
            ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=_NR_KSEF_ZAL_JPK, zaliczka=_ZALICZKA_JPK),
        ),
    )


def _zapisz_xml(conn, tmp_path, faktura_id: int, dane: DaneFaktury) -> None:
    """XML tak, jak zapisuje go `faktury.wystaw`: rejestr VAT czyta z niego kwoty ZAL i ROZ."""
    sciezka = tmp_path / f"faktura-{faktura_id}.xml"
    sciezka.write_bytes(buduj_fa3(dane))
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))


def _zaliczka_marcowa(conn, tmp_path) -> int:
    """ZAL: wpłata 10.03, faktura wystawiona 02.04. Zamówienie 3000,00 zł netto przy 23%, zaliczka
    1230,00 zł brutto: netto 1000,00 i VAT 230,00 z wzoru art. 106f ust. 1 pkt 3. Rejestr VAT czyta
    te kwoty z XML, więc XML jest zapisany tak, jak robi to `faktury.wystaw`."""
    zal = _dodaj_fakture_sprzedazy(
        conn, numer="ZAL/2026/1", data="2026-04-02", pozycje=(("23", "3000.00", "690.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'ZAL', data_sprzedazy = '2026-03-10', "
        "netto = '1000.00', vat = '230.00', brutto = '1230.00' WHERE id = ?",
        (zal,),
    )
    _zapisz_xml(conn, tmp_path, zal, _zal_jpk(date(2026, 4, 2)))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, zal)
    return zal


def test_zaliczka_wplacona_w_marcu_a_wystawiona_w_kwietniu_jest_w_deklaracji_za_marzec(conn, cfg, walidator, tmp_path):
    _zaliczka_marcowa(conn, tmp_path)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-03", Decimal("0"))
    marzec = v7m.generuj(conn, cfg, "2026-03", data_wytworzenia=datetime(2026, 4, 20, 8, 0, 0))
    assert walidator.waliduj(marzec.xml_bytes).ok is True
    # Data otrzymania zapłaty (P_6) idzie do DataSprzedazy, data wystawienia zostaje osobno.
    assert b"<DataWystawienia>2026-04-02</DataWystawienia>" in marzec.xml_bytes
    assert b"<DataSprzedazy>2026-03-10</DataSprzedazy>" in marzec.xml_bytes
    assert b"<K_19>1000.00</K_19>" in marzec.xml_bytes
    assert b"<K_20>230.00</K_20>" in marzec.xml_bytes

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-04", Decimal("0"))
    kwiecien = v7m.generuj(conn, cfg, "2026-04", data_wytworzenia=datetime(2026, 5, 20, 8, 0, 0))
    assert len(kwiecien.dane.sprzedaz) == 0


def test_rozliczenie_w_kwietniu_wnosi_do_jpk_tylko_pozostala_czesc(conn, cfg, walidator, tmp_path):
    zal = _zaliczka_marcowa(conn, tmp_path)
    roz = _dodaj_fakture_sprzedazy(
        conn, numer="ROZ/2026/1", data="2026-04-30", pozycje=(("23", "3000.00", "690.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'ROZ', netto = '2000.00', vat = '460.00', "
        "brutto = '2460.00', netto_przychodu = '3000.00' WHERE id = ?",
        (roz,),
    )
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz, zal)
    )
    _zapisz_xml(conn, tmp_path, roz, _roz_jpk())
    conn.commit()
    rv.zasilanie_sprzedaz(conn, roz)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-04", Decimal("0"))
    kwiecien = v7m.generuj(conn, cfg, "2026-04", data_wytworzenia=datetime(2026, 5, 20, 8, 0, 0))
    assert walidator.waliduj(kwiecien.xml_bytes).ok is True
    # Pełne zamówienie 3000,00 minus zaliczka 1000,00 netto; VAT 690,00 minus 230,00.
    assert b"<K_19>2000.00</K_19>" in kwiecien.xml_bytes
    assert b"<K_20>460.00</K_20>" in kwiecien.xml_bytes
    assert b"<DowodSprzedazy>ROZ/2026/1</DowodSprzedazy>" in kwiecien.xml_bytes


def _ulga_na_fakture_sprzedazy(conn, monkeypatch):
    # FV 1000 + 230 (brutto 1230), termin 2.02.2026, nabywca czynny. Ulga od 3.05.2026, zastosowana 10.05,
    # więc okres ulgi to 2026-05 (art. 89a ust. 1 i 1a). Ulga wymaga zapisanego właściciela bazy (`operacja`).
    oznacz_podmiot(conn)
    faktura = _dodaj_fakture_sprzedazy(conn, data="2026-01-29")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_rodzaj_id = 'nip', brutto = '1230.00', "
        "weryfikacja_bialej_listy = '{\"status_vat\": \"Czynny\"}' WHERE id = ?",
        (faktura,),
    )
    conn.commit()
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_z_xml", lambda _conn, _id: date(2026, 2, 2))
    korekty_vat.zastosuj_ulge_zle_dlugi(
        conn, faktura_sprzedazy_id=faktura, dzisiaj=date(2026, 5, 10), kontekst=kontekst_testowy()
    )
    return faktura


def test_ulga_w_okresie_ulgi_ma_korekte_w_ewidencji_i_p68_p69_i_przechodzi_xsd(
    conn, cfg, walidator, monkeypatch
):
    # Ulga 1000 + 230 w 05.2026 bez zapłaty: K_19 = -1000 i K_20 = -230 z KorektaPodstawyOpodt = 1 oraz
    # TerminPlatnosci = 2026-02-02 (art. 89a ust. 1). Deklaracja: P_68 = -1000, P_69 = -230.
    _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    sprzedaz, zakup = korekty_vat.wiersze_okresu(conn, "2026-05")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-05", Decimal("0"))
    wynik = v7m.generuj(
        conn,
        cfg,
        "2026-05",
        korekty=jpk_dane.KorektyZakupu(sprzedaz=sprzedaz, zakup=zakup),
        data_wytworzenia=datetime(2026, 6, 20, 8, 0, 0),
    )

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert b"<KorektaPodstawyOpodt>1</KorektaPodstawyOpodt><TerminPlatnosci>2026-02-02</TerminPlatnosci>" in wynik.xml_bytes
    assert b"<K_19>-1000.00</K_19>" in wynik.xml_bytes
    assert b"<K_20>-230.00</K_20>" in wynik.xml_bytes
    assert wynik.dane.p_68_korekta_podstawy == Decimal("-1000")
    assert wynik.dane.p_69_korekta_podatku == Decimal("-230")
    assert b"<P_68>-1000</P_68><P_69>-230</P_69>" in wynik.xml_bytes


def test_np_ii_z_faktury_idzie_do_k11_i_k12_a_p12_tylko_z_np_ii(conn, cfg, walidator):
    # Ręcznie, netto zł: np I 500,00 (tylko K_11) i np II 1000,00 (K_11 i K_12, art. 100 ust. 1 pkt 4).
    # Deklaracja: P_11 = 500 + 1000 = 1500, P_12 = 1000 (tylko np II), P_37 = 1500 (suma K_11).
    np_i = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("np I", "500.00", "0.00"),))
    np_ii = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("np II", "1000.00", "0.00"),))
    rv.zasilanie_sprzedaz(conn, np_i)
    rv.zasilanie_sprzedaz(conn, np_ii)

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0))

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert wynik.xml_bytes.count(b"<K_12>1000.00</K_12>") == 1
    assert wynik.xml_bytes.count(b"<K_11>1000.00</K_11>") == 1
    assert b"<P_11>1500</P_11>" in wynik.xml_bytes
    assert b"<P_12>1000</P_12>" in wynik.xml_bytes
    assert b"<P_37>1500</P_37>" in wynik.xml_bytes


def test_zwrot_z_zaplaty_po_zlozeniu_ma_data_zaplaty_i_bez_p68_przechodzi_xsd(
    conn, cfg, walidator, monkeypatch
):
    # JPK za 05 złożony 25.05.2026, zapłata 10.06.2026: w 06 plus 1000 + 230 z DataZaplaty (art. 89a ust. 4).
    # Zwrot nie ma terminu, więc w deklaracji za 06 nie ma P_68 ani P_69.
    faktura = _ulga_na_fakture_sprzedazy(conn, monkeypatch)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-05', '2026-05-25T09:00:00', 'przyjete', 'recznie')"
    )
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, "
        "typ_zrodla, hash_pozycji, faktura_sprzedazy_id) VALUES ('PL', '2026-06-10', '1230.00', 'x', "
        "'x', 'mt940', 'hash-jpk-zwrot-zaplata', ?)",
        (faktura,),
    )
    conn.commit()
    sprzedaz, zakup = korekty_vat.wiersze_okresu(conn, "2026-06")

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-06", Decimal("0"))
    wynik = v7m.generuj(
        conn,
        cfg,
        "2026-06",
        korekty=jpk_dane.KorektyZakupu(sprzedaz=sprzedaz, zakup=zakup),
        data_wytworzenia=datetime(2026, 7, 20, 8, 0, 0),
    )

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    assert b"<KorektaPodstawyOpodt>1</KorektaPodstawyOpodt><DataZaplaty>2026-06-10</DataZaplaty>" in wynik.xml_bytes
    assert b"<K_19>1000.00</K_19>" in wynik.xml_bytes
    assert b"<P_68>" not in wynik.xml_bytes


def test_faktura_offline_odrzucona_w_dosylce_nie_wchodzi_do_jpk_za_okres(conn):
    # Faktura offline 1000 zł netto + 230 zł VAT (23 %) trafia do rejestru przy wystawieniu. KSeF odrzuca ją
    # w dosyłce: wiersz rejestru zostaje do zastępczej, więc JPK za listopad 2026 go nie wykazuje.
    # Ręcznie: K_19 = 0,00 zł, bo 1000 zł netto i 230 zł VAT są do wyjęcia z okresu.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", data="2026-11-05", status="offline", nr_ksef=None,
        pozycje=(("23", "1000.00", "230.00"),),
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = 'test' WHERE id = ?", (faktura_id,)
    )
    conn.commit()

    dane = jpk_dane.zbierz(conn, "2026-11")

    assert dane.sprzedaz == ()
    assert sum((w.kwoty.get("k_19", Decimal("0")) for w in dane.sprzedaz), Decimal("0")) == Decimal("0.00")


def test_dwie_korekty_tego_samego_okresu_w_jednej_transakcji_dostaja_osobne_pliki(conn, cfg, walidator):
    """Dwie korekty tego samego okresu w jednej transakcji: każda dostaje własny plik (`_korekta`, `_korekta2`)
    i własną treść. Zapis pierwszej czeka w `plik_oczekujacy` do końca transakcji, więc nazwa drugiej musi
    uwzględnić ten zaległy zapis. Na starym kodzie obie generacje dostają `_korekta`, a druga kasuje bajty pierwszej."""
    conn.execute(
        """
        INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo)
        VALUES ('inny', 'JPK_V7M', '2026-10', '2026-11-25', 'przyjete', 'program')
        """
    )
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    with transakcja(conn):
        pierwsza = v7m.generuj(
            conn, cfg, "2026-10", data_wytworzenia=datetime(2026, 11, 20, 8, 0, 0), uzasadnienie="Pominięta faktura"
        )
        f_druga = _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/2", data="2026-10-06", pozycje=(("23", "500.00", "115.00"),)
        )
        rv.zasilanie_sprzedaz(conn, f_druga)
        druga = v7m.generuj(
            conn, cfg, "2026-10", data_wytworzenia=datetime(2026, 11, 21, 8, 0, 0), uzasadnienie="Druga korekta"
        )
    assert pierwsza.sciezka_xml.name == "JPK_V7M_2026-10_korekta.xml"
    assert druga.sciezka_xml.name == "JPK_V7M_2026-10_korekta2.xml"
    assert pierwsza.sciezka_xml.read_bytes() == pierwsza.xml_bytes
    assert druga.sciezka_xml.read_bytes() == druga.xml_bytes
    assert pierwsza.xml_bytes != druga.xml_bytes
