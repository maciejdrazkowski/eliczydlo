"""Zeznanie PIT-36L w XML.

Trzy poziomy: generator na `DaneRoczneP36L` zbudowanym ręcznie (bez bazy,
oba warianty schematu), usługa `uslugi.podatki.zeznanie_pit36l_xml` na
bazie testowej roku 2026 (start 14.07.2026), porównywana bajtowo ze złotym
plikiem, oraz łańcuch KPiR -> silnik zaliczki -> XML na bazie (sekcja na końcu).
Złote pliki są jawnie syntetyczne (`*_syntetyczny.xml`)."""

from __future__ import annotations

import dataclasses
import hashlib
import os
import sqlite3
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.plik_wyniku import PlikWynikuError, ponow_oczekujace
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale, zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, pit36_ulgi, pit36l_roczny, pit36l_xml, stawki, wplaty
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import zaliczki_sposob
from eliczydlo.podatki.pit36l_roczny import DaneRoczneP36L
from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki.wzory_pit36l import wzor_dla_roku
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import podmiot as uslugi_podmiot
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_profil_vat, zasiej_koszt_kpir, zasiej_zbieg_tytulow
from tests.test_podatki_pit36_roczny import _dzialalnosc_zakonczona_w_czerwcu

_GOLDEN = REPO_ROOT / "src" / "tests" / "golden"
_GOLDEN_2025 = _GOLDEN / "PIT-36L_2025_syntetyczny.xml"
_GOLDEN_2026 = _GOLDEN / "PIT-36L_2026_syntetyczny.xml"
_DZIS = date(2027, 3, 15)
_D = Decimal

_PODATNIK = pit36l_xml.DanePodatnika(
    nip="1122003017",
    imie="Jan",
    nazwisko="Testowy",
    data_urodzenia=date(1990, 1, 1),
    kod_urzedu="0202",
)


def _dane(rok: int, **nadpisz: Decimal) -> DaneRoczneP36L:
    """Rok jawnie syntetyczny, policzony ręcznie:
    dochód 60 000,00 − 10 000,50 = 49 999,50; odliczenie 2 450,00;
    podstawa 47 549,50 -> 47 550; podatek 47 550 × 19 % = 9 034,50 -> 9 035;
    zaliczki należne 5 × 1 807 = 9 035, zapłacone 5 × 1 600 = 8 000;
    do zapłaty 9 035 − 8 000 = 1 035."""
    pola: dict[str, Decimal] = dict(
        przychod_roczny=_D("60000.00"),
        koszty_roczne=_D("10000.50"),
        remanent_poczatkowy=_D("0"),
        remanent_koncowy=_D("0"),
        korekta_remanentowa=_D("0"),
        dochod_roczny=_D("49999.50"),
        odliczenie_skladek_spolecznych=_D("0"),
        skladka_zdrowotna_roczna=_D("3000.00"),
        skladka_zdrowotna_zaplacona_w_roku=_D("2450.00"),
        odliczenie_skladki_zdrowotnej=_D("2450.00"),
        dochod_po_odliczeniu=_D("47549.50"),
        podstawa_przed_strata=_D("47550"),
        strata_odliczona=_D("0"),
        podstawa_opodatkowania=_D("47550"),
        podatek_nalezny_roczny=_D("9035"),
        zaliczki_nalezne_rocznie=_D("9035"),
        zaliczki_zaplacone_rocznie=_D("8000"),
        kwota_do_doplaty=_D("1035"),
    )
    pola.update(nadpisz)
    return DaneRoczneP36L(rok=rok, **pola)


def _zaliczki() -> list[pit36l_xml.ZaliczkaMiesiaca]:
    return [pit36l_xml.ZaliczkaMiesiaca(m, _D("1807"), _D("1600")) for m in range(8, 13)]


def _xml_recznie(rok: int) -> bytes:
    poz = pit36l_xml.pozycje(_dane(rok), _zaliczki(), stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    return pit36l_xml.buduj_xml(poz, _PODATNIK, wzor_dla_roku(rok), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)


def _wartosc(xml: bytes, poz: str, *, pitb: bool = False) -> Decimal:
    drzewo = etree.fromstring(xml)
    sciezka = "{*}Zalaczniki/*/{*}PozycjeSzczegolowe" if pitb else "{*}PozycjeSzczegolowe"
    wezly = drzewo.findall(f"{sciezka}/{{*}}{poz}")
    assert len(wezly) == 1, poz
    return Decimal(wezly[0].text)


# --- generator na danych zbudowanych w teście ---------------------


@pytest.mark.parametrize("rok", [2025, 2026])
def test_dane_z_testu_przechodza_xsd_wzoru_roku(rok: int):
    xml = _xml_recznie(rok)
    wzor = wzor_dla_roku(rok)

    wynik = WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / wzor.plik_xsd).waliduj(xml)
    assert wynik.ok, wynik.bledy
    assert etree.QName(etree.fromstring(xml)).namespace == wzor.przestrzen_nazw


def test_pozycje_rowne_polom_danych_rocznych():
    xml = _xml_recznie(2025)
    dane = _dane(2025)

    assert _wartosc(xml, "P_28") == dane.przychod_roczny
    assert _wartosc(xml, "P_29") == dane.koszty_roczne
    assert _wartosc(xml, "P_30") == dane.dochod_roczny
    assert _wartosc(xml, "P_41") == dane.odliczenie_skladki_zdrowotnej
    assert _wartosc(xml, "P_73") == dane.podstawa_opodatkowania
    assert _wartosc(xml, "P_74") == _D("9034.50")
    assert _wartosc(xml, "P_81") == dane.podatek_nalezny_roczny
    assert _wartosc(xml, "P_82") == dane.zaliczki_nalezne_rocznie
    assert _wartosc(xml, "P_32") == dane.zaliczki_nalezne_rocznie
    assert _wartosc(xml, "P_115") == dane.zaliczki_nalezne_rocznie
    assert _wartosc(xml, "P_136") == dane.zaliczki_zaplacone_rocznie
    assert _wartosc(xml, "P_137") == dane.zaliczki_zaplacone_rocznie
    assert _wartosc(xml, "P_145") == dane.kwota_do_doplaty
    assert _wartosc(xml, "P_83") == _D("0")
    # Miesiące: VIII = P_110 / P_131, XII = P_114 / P_135; I–VII bez pozycji.
    assert _wartosc(xml, "P_110") == _D("1807")
    assert _wartosc(xml, "P_135") == _D("1600")
    assert not etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_85")
    # PIT/B: P_7–P_9, łącznie P_22–P_24 i P_30–P_32 (grosze, nie złote).
    for poz in ("P_7", "P_22", "P_30"):
        assert _wartosc(xml, poz, pitb=True) == dane.przychod_roczny
    for poz in ("P_8", "P_23", "P_31"):
        assert _wartosc(xml, poz, pitb=True) == dane.koszty_roczne
    for poz in ("P_9", "P_24", "P_32"):
        assert _wartosc(xml, poz, pitb=True) == dane.dochod_roczny


def test_nadplata_idzie_do_p146_i_p84():
    dane = _dane(
        2026,
        zaliczki_nalezne_rocznie=_D("10000"),
        zaliczki_zaplacone_rocznie=_D("10000"),
        kwota_do_doplaty=_D("-965"),
    )
    zaliczki = [pit36l_xml.ZaliczkaMiesiaca(m, _D("2000"), _D("2000")) for m in range(8, 13)]
    poz = pit36l_xml.pozycje(dane, zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    xml = pit36l_xml.buduj_xml(poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)

    assert _wartosc(xml, "P_84") == _D("965")
    assert _wartosc(xml, "P_146") == _D("965")
    assert not etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_145")


# --- determinizm i złoty plik ---------------------------------------


def test_dwa_przebiegi_bajt_w_bajt_i_zloty_plik_2025():
    assert _xml_recznie(2025) == _xml_recznie(2025)
    assert _xml_recznie(2025) == _GOLDEN_2025.read_bytes()


# --- odmowy generatora ------------------------------------------------------


def test_korekta_remanentowa_odmowa():
    dane = _dane(2026, remanent_koncowy=_D("500"), korekta_remanentowa=_D("500"))
    with pytest.raises(PodatkiError, match="korektę remanentową"):
        pit36l_xml.pozycje(dane, _zaliczki(), stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")


def test_strata_roku_idzie_do_poz_31_a_poz_30_jest_zerem_i_xml_przechodzi_xsd():
    # Przychód 60 000, koszty 70 000: dochód −10 000 zł. Poz. 30 to zero, bo schemat nie
    # przyjmuje wartości ujemnej, a 10 000 zł idzie do poz. 31. Bez zaliczek i podatku.
    dane = _dane(
        2026,
        koszty_roczne=_D("70000.00"),
        dochod_roczny=_D("-10000.00"),
        skladka_zdrowotna_roczna=_D("0.00"),
        skladka_zdrowotna_zaplacona_w_roku=_D("0.00"),
        odliczenie_skladki_zdrowotnej=_D("0.00"),
        dochod_po_odliczeniu=_D("0.00"),
        podstawa_przed_strata=_D("0"),
        podstawa_opodatkowania=_D("0"),
        podatek_nalezny_roczny=_D("0"),
        zaliczki_nalezne_rocznie=_D("0"),
        zaliczki_zaplacone_rocznie=_D("0"),
        kwota_do_doplaty=_D("0"),
    )
    zaliczki = [pit36l_xml.ZaliczkaMiesiaca(m, _D("0"), _D("0")) for m in range(1, 13)]
    poz = pit36l_xml.pozycje(dane, zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    xml = pit36l_xml.buduj_xml(poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)

    assert WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / wzor_dla_roku(2026).plik_xsd).waliduj(xml).ok
    assert _wartosc(xml, "P_28") == _D("60000")
    assert _wartosc(xml, "P_30") == _D("0")
    assert _wartosc(xml, "P_31") == _D("10000")
    assert _wartosc(xml, "P_73") == _D("0")
    assert _wartosc(xml, "P_81") == _D("0")
    # PIT/B: strata zajmuje miejsce dochodu, czyli poz. 10, 25 i 33; poz. 9, 24 i 32 nie ma.
    for poz_b in ("P_10", "P_25", "P_33"):
        assert _wartosc(xml, poz_b, pitb=True) == _D("10000")
    for poz_b in ("P_9", "P_24", "P_32"):
        assert not etree.fromstring(xml).findall(f"{{*}}Zalaczniki/*/{{*}}PozycjeSzczegolowe/{{*}}{poz_b}")
    assert not etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_41")


def test_suma_zaliczek_miesiecznych_inna_niz_narastajaca_to_blad_programu():
    # Suma należnych miesięcznych i zaliczka narastająco za grudzień liczą się z tej
    # samej sumy (art. 44 ust. 3f), więc rozbieżność to błąd kodu, nie dane do odmowy.
    zaliczki = _zaliczki()
    zaliczki[0] = pit36l_xml.ZaliczkaMiesiaca(8, _D("1900"), _D("1600"))
    with pytest.raises(AssertionError, match="należnych"):
        pit36l_xml.pozycje(_dane(2026), zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")


def test_zaplacona_zaliczka_z_groszami_odmowa():
    zaliczki = _zaliczki()
    zaliczki[0] = pit36l_xml.ZaliczkaMiesiaca(8, _D("1807"), _D("1599.50"))
    zaliczki[1] = pit36l_xml.ZaliczkaMiesiaca(9, _D("1807"), _D("1600.50"))
    with pytest.raises(PodatkiError, match="grosze"):
        pit36l_xml.pozycje(_dane(2026), zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")


def test_xml_niezgodny_z_xsd_odmowa():
    poz = pit36l_xml.pozycje(_dane(2026), _zaliczki(), stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    zly = pit36l_xml.DanePodatnika("123", "Jan", "Testowy", date(1990, 1, 1), "0202")
    with pytest.raises(PodatkiError, match="nie przechodzi"):
        pit36l_xml.buduj_xml(poz, zly, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)


@pytest.mark.parametrize("rok", [2025, 2026])
def test_kod_urzedu_spoza_wzoru_odmowa_przez_xsd(rok: int):
    # Schematy PIT-36L importują wykaz ExWUS, w którym nie ma 0271, choć jest w pełnym
    # wykazie programu. Walidacja XSD zatrzymuje więc kod przed powstaniem pliku.
    poz = pit36l_xml.pozycje(_dane(rok), _zaliczki(), stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    zly = dataclasses.replace(_PODATNIK, kod_urzedu="0271")
    with pytest.raises(PodatkiError, match="nie przechodzi") as blad:
        pit36l_xml.buduj_xml(poz, zly, wzor_dla_roku(rok), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)
    assert "'0271'" in str(blad.value)


@pytest.mark.parametrize("rok", [2025, 2026])
def test_kod_urzedu_z_wykazu_wzoru_przechodzi_xsd(rok: int):
    poz = pit36l_xml.pozycje(_dane(rok), _zaliczki(), stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    inny = dataclasses.replace(_PODATNIK, kod_urzedu="2210")
    xml = pit36l_xml.buduj_xml(poz, inny, wzor_dla_roku(rok), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)
    assert etree.fromstring(xml).find("{*}Naglowek/{*}KodUrzedu").text == "2210"


# --- rok bez wzoru ------------------------------------------------------


@pytest.mark.parametrize("rok", [2024, 2027])
def test_rok_bez_wzoru_odmowa(rok: int):
    with pytest.raises(PodatkiError, match=f"za rok {rok}"):
        wzor_dla_roku(rok)


# --- usługa na bazie testowej ------------------------------


def _config(tmp_path: Path, *, bez: str | None = None) -> Path:
    """Config JDG; `bez` pomija jedną linię (klucz), żeby sprawdzić odmowę."""
    linie = {
        "data_urodzenia": 'data_urodzenia = "1990-01-01"\n',
        "adres_zamieszkania": 'adres_zamieszkania = "ul. Testowa 1, 00-001 Testowo"\n',
        "kod_urzedu_skarbowego": 'kod_urzedu_skarbowego = "0202"\n',
    }
    if bez is not None:
        linie[bez] = ""
    (tmp_path / "dane").mkdir(exist_ok=True)
    plik = tmp_path / "config.toml"
    plik.write_text(
        "[baza]\nmigracja_przy_starcie = true\n\n"
        '[harmonogram]\nsystem = "schtasks"\n\n'
        '[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n\n'
        '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\n'
        + linie["data_urodzenia"]
        + 'email = "test@example.com"\n'
        + linie["adres_zamieszkania"]
        + "\n[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\nbiezace = "biezace"\n\n'
        '[zus]\nnazwa_skrocona_platnika = "Testowa JDG"\n\n'
        "[jpk]\n" + linie["kod_urzedu_skarbowego"],
        encoding="utf-8",
    )
    return plik


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str, nr: int) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis=f"Faktura {nr}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _zbuduj_rok_2026(
    conn: sqlite3.Connection,
    kod_urzedu: str = "0202",
    przed_zamknieciem: Callable[[sqlite3.Connection], None] | None = None,
) -> None:
    """Rok 2026 od 13.07: przychód co miesiąc (rośnie zaliczka narastająca),
    koszt 1 000 zł w sierpniu, remanenty zerowe, składka zapłacona w 2026
    za VII–XI, zaliczki zapłacone za VII–XI (grudniowe — w 2027, poza
    ewidencją tego testu). `przed_zamknieciem` działa, zanim miesiące się
    zamkną: zbycie wymaga otwartego miesiąca."""
    zasiej_zbieg_tytulow(conn)
    oznacz_profil_vat(conn, kod_urzedu_skarbowego=kod_urzedu)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES ('9999999999-20260805-ABCDEF123456-A1', 'FZ/1', '1112223344',
                  'Dostawca', '1122003017', '2026-08-05', '2026-08-05', '2026-08-05',
                  '2026-08-05', '1000.00', '230.00', '1230.00', 'PLN', 'x.xml', 'ok')
        """
    )
    conn.commit()
    kpir_model.zaksieguj_fakture_zakupu(
        conn, db.wymagany_lastrowid(cur), miesiac="2026-08", kolumna_kosztu="15"
    )
    for nr, (miesiac, kwota) in enumerate(
        [
            ("2026-07", "4000.00"),
            ("2026-08", "6000.00"),
            ("2026-09", "8000.00"),
            ("2026-10", "8000.00"),
            ("2026-11", "9000.00"),
            ("2026-12", "9500.00"),
        ],
        start=1,
    ):
        _przychod(conn, miesiac, kwota, nr)
    if przed_zamknieciem is not None:
        przed_zamknieciem(conn)
    for m in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    for m in range(7, 12):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(2026, m + 1, 20),
            okres=f"2026-{m:02d}",
            kwota=Decimal("432.54"),
        )
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
            data_wplaty=date(2026, m + 1, 20),
            okres=f"2026-{m:02d}",
            kwota=Decimal("700"),
        )


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = core_config.wczytaj(sciezka_config=_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    yield cfg, conn
    conn.close()


def test_usluga_2026_xsd_zloty_plik_i_zapis(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)

    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    assert wynik.sciezka == sciezka
    assert sciezka.read_bytes() == wynik.xml
    assert wynik.sha256 == hashlib.sha256(sciezka.read_bytes()).hexdigest()
    assert WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / "PIT-36L(21)_v2-0E_schemat.xsd").waliduj(
        wynik.xml
    ).ok
    assert wynik.xml == _GOLDEN_2026.read_bytes()

    # Kwoty z jednego źródła: `pit36l_roczny.wylicz` na tej samej bazie.
    dane = pit36l_roczny.wylicz(conn, 2026)
    assert _wartosc(wynik.xml, "P_28") == dane.przychod_roczny == _D("44500.00")
    assert _wartosc(wynik.xml, "P_29") == dane.koszty_roczne == _D("1000.00")
    assert _wartosc(wynik.xml, "P_81") == dane.podatek_nalezny_roczny
    assert _wartosc(wynik.xml, "P_136") == dane.zaliczki_zaplacone_rocznie == _D("3500")
    # Lipiec (start działalności) = P_109 / P_130; I–VI bez pozycji.
    assert _wartosc(wynik.xml, "P_130") == _D("700")
    assert wynik.adres_zamieszkania == "ul. Testowa 1, 00-001 Testowo"
    assert wynik.podatnik.kod_urzedu == "0202"


def test_usluga_dwa_przebiegi_te_same_bajty(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)

    pierwszy = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS).xml
    drugi = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS).xml
    assert pierwszy == drugi


# Kod urzędu PIT-36L bierze się z profilu, nie z `config.toml`, więc brak klucza w configu
# nie jest tu odmową konfiguracji (profil go zastępuje).
@pytest.mark.parametrize("klucz", ["data_urodzenia", "adres_zamieszkania"])
def test_brak_pola_konfiguracji_odmowa_z_nazwa_klucza_bez_pliku(tmp_path: Path, klucz: str):
    cfg = core_config.wczytaj(sciezka_config=_config(tmp_path, bez=klucz))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    try:
        _zbuduj_rok_2026(conn)
        with pytest.raises(KonfiguracjaError, match=klucz):
            uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    finally:
        conn.close()
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


def test_usluga_rok_bez_wzoru_bez_pliku(jdg):
    cfg, conn = jdg
    with pytest.raises(PodatkiError):
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2027, dzis=_DZIS)
    assert not (cfg.sciezka("biezace") / "2027").exists()


def test_usluga_kod_0271_odmowa_bez_pliku(tmp_path: Path):
    plik_config = _config(tmp_path)
    plik_config.write_text(
        plik_config.read_text(encoding="utf-8").replace(
            'kod_urzedu_skarbowego = "0202"', 'kod_urzedu_skarbowego = "0271"'
        ),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    _zbuduj_rok_2026(conn, kod_urzedu="0271")

    with pytest.raises(PodatkiError, match="nie przechodzi"):
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    conn.close()

    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


def test_cli_pit36l_xml_zapisuje_plik_i_wydruk_kontrolny(tmp_path: Path, capsys):
    plik_config = _config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    _zbuduj_rok_2026(conn)
    conn.close()

    kod = main(["--config", str(plik_config), "podatki", "pit36l-xml", "--rok", "2026"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    assert sciezka.read_bytes() == _GOLDEN_2026.read_bytes()
    assert f"Zapisano: {sciezka}" in wyjscie
    assert hashlib.sha256(sciezka.read_bytes()).hexdigest() in wyjscie
    assert "ul. Testowa 1, 00-001 Testowo" in wyjscie
    assert "| P_145 |" in wyjscie


def test_cli_pit36l_xml_odmowa_kod_1_bez_pliku(tmp_path: Path, capsys):
    plik_config = _config(tmp_path, bez="adres_zamieszkania")
    cfg = core_config.wczytaj(sciezka_config=plik_config)

    kod = main(["--config", str(plik_config), "podatki", "pit36l-xml", "--rok", "2026"])

    assert kod == 1
    assert "adres_zamieszkania" in capsys.readouterr().out
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


# --- nieaktualny plik, zapis atomowy, treść odmów ---------


def _wymus_zbycie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pit36l_xml, "zbycie_skladnika_w_roku", lambda conn, rok: True)


def test_odmowa_zmienia_nazwe_starego_pliku_na_nieaktualny(jdg, monkeypatch):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    nieaktualny = wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny")
    assert wynik.sciezka.exists()
    assert not nieaktualny.exists()

    _wymus_zbycie(monkeypatch)
    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert not wynik.sciezka.exists()
    assert nieaktualny.read_bytes() == wynik.xml
    assert any(str(nieaktualny) in n for n in blad.value.__notes__)


def test_druga_odmowa_nadpisuje_poprzedni_nieaktualny(jdg, monkeypatch):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    pierwszy = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    with monkeypatch.context() as m:
        _wymus_zbycie(m)
        with pytest.raises(PodatkiError):
            uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    nieaktualny = pierwszy.sciezka.with_name(pierwszy.sciezka.name + ".nieaktualny")
    nieaktualny.write_bytes(b"stary nieaktualny")
    drugi = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    _wymus_zbycie(monkeypatch)
    with pytest.raises(PodatkiError):
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert nieaktualny.read_bytes() == drugi.xml


def test_odmowa_bez_starego_pliku_bez_notatki_i_bez_nieaktualnego(jdg, monkeypatch):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    _wymus_zbycie(monkeypatch)

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert not getattr(blad.value, "__notes__", [])
    katalog = cfg.sciezka("biezace") / "2026" / "deklaracje"
    assert not katalog.exists() or not list(katalog.glob("2026-pit36l*"))


def test_nieudany_zapis_zostawia_stary_plik_i_nie_zostawia_tmp(jdg, monkeypatch):
    # Wpis jest zapisany przed plikiem: gdy `os.replace` padnie, plik czeka w `plik_oczekujacy`,
    # a stare bajty zostają pod aktualną nazwą. Po przywróceniu `os.replace` ponowienie
    # zapisuje bajty z bazy, czyli ten sam XML, który poszedł do dziennika.
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    sciezka.parent.mkdir(parents=True)
    sciezka.write_bytes(b"stare bajty")

    def nie_zamieniaj(src, dst):
        raise OSError("plik zajęty")

    with monkeypatch.context() as m:
        m.setattr(os, "replace", nie_zamieniaj)
        with pytest.raises(PlikWynikuError) as blad:
            uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert sciezka.read_bytes() == b"stare bajty"
    assert not sciezka.with_name(sciezka.name + ".tmp").exists()
    assert any("Nie udało się zmienić nazwy" in n for n in blad.value.__notes__)
    (bajty_oczekujace,) = conn.execute(
        "SELECT bajty FROM plik_oczekujacy WHERE sciezka = ?", (str(sciezka),)
    ).fetchone()

    ponow_oczekujace(conn)

    assert sciezka.read_bytes() == bytes(bajty_oczekujace)


def test_odmowa_po_nieudanym_zapisie_nie_wraca_stara_tresc_z_oczekujacego(jdg, monkeypatch):
    """Zapis na dysk padł, więc bajty czekają w `plik_oczekujacy`. Kolejne wywołanie odmawia (zbycie). Odmowa porzuca
    oczekujące bajty, więc `ponow_oczekujace` nic nie zapisuje pod bieżącą nazwą. Przed poprawką `plik ponow`
    przywróciłby XML sprzed odmowy."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"

    def nie_zamieniaj(src, dst):
        raise OSError("plik zajęty")

    with monkeypatch.context() as m:
        m.setattr(os, "replace", nie_zamieniaj)
        with pytest.raises(PlikWynikuError):
            uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    _wymus_zbycie(monkeypatch)
    with pytest.raises(PodatkiError):
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert ponow_oczekujace(conn) == ([], [])
    assert not sciezka.exists()


def test_zlozone_zeznanie_pit36l_po_odmowie_nie_zmienia_nazwy(jdg, monkeypatch):
    """Złożony plik zostaje pod swoją nazwą także po odmowie kolejnego wywołania (jak PIT-28). Przed poprawką
    odmowa zmieniała jego nazwę na `.nieaktualny`, a złożony plik nie jest już tym, który wyjdzie."""
    cfg, conn = jdg
    # Podmiot zapisuje program przy inicjacji z config.toml, tak jak przy pierwszym otwarciu bazy.
    uslugi_podmiot.zapewnij_podmiot(cfg, conn)
    _zbuduj_rok_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("test PIT-36L po złożeniu"),
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-03-15",
        okres="2026",
        plik_zlozony=wynik.sciezka,
    )
    _wymus_zbycie(monkeypatch)

    with pytest.raises(PodatkiError):
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert wynik.sciezka.read_bytes() == wynik.xml
    assert not wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny").exists()


def test_wycofany_zapis_nie_zostawia_pliku_pit36l(jdg):
    # Plik powstaje dopiero po commicie: przerwany blok transakcji nie zostawia XML na dysku.
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"

    with pytest.raises(RuntimeError):
        with transakcja(conn):
            uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
            raise RuntimeError("przerwanie po zapisie")

    assert not sciezka.exists()


def test_zapis_przez_plik_tymczasowy_nie_zostawia_tmp(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)

    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert wynik.sciezka.read_bytes() == wynik.xml
    assert sorted(p.name for p in wynik.sciezka.parent.glob("2026-pit36l*")) == [
        "2026-pit36l.xml"
    ]


def test_odmowa_przy_zajetym_starym_pliku_nie_jest_zasloniona_przez_permission_error(
    jdg, monkeypatch
):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    _wymus_zbycie(monkeypatch)

    def zajety(src, dst):
        raise PermissionError("plik otwarty w innym programie")

    monkeypatch.setattr(os, "replace", zajety)
    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert wynik.sciezka.exists()
    notatki = " ".join(blad.value.__notes__)
    assert "Nie udało się zmienić nazwy" in notatki
    assert "plik otwarty w innym programie" in notatki
    assert "nie składaj go" in notatki


def test_przerwanie_w_trakcie_zapisu_oznacza_stary_plik_jako_nieaktualny(jdg, monkeypatch):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    nieaktualny = wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny")

    def przerwij(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(pit36l_xml, "buduj_xml", przerwij)
    with pytest.raises(KeyboardInterrupt) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert not wynik.sciezka.exists()
    assert nieaktualny.read_bytes() == wynik.xml
    assert any(str(nieaktualny) in n for n in blad.value.__notes__)


def test_cli_odmowa_ostrzega_o_nieaktualnym_pliku(tmp_path: Path, capsys, monkeypatch):
    plik_config = _config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    _zbuduj_rok_2026(conn)
    conn.close()
    argv = ["--config", str(plik_config), "podatki", "pit36l-xml", "--rok", "2026"]
    assert main(argv) == 0
    capsys.readouterr()
    sciezka = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    stare = sciezka.read_bytes()

    _wymus_zbycie(monkeypatch)
    kod = main(argv)

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "UWAGA:" in wyjscie
    assert "2026-pit36l.xml.nieaktualny" in wyjscie
    assert not sciezka.exists()
    assert sciezka.with_name("2026-pit36l.xml.nieaktualny").read_bytes() == stare


def test_cli_wydruk_pyta_o_zbycie_skladnika_majatku(tmp_path: Path, capsys):
    plik_config = _config(tmp_path)
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    _zbuduj_rok_2026(conn)
    conn.close()

    kod = main(["--config", str(plik_config), "podatki", "pit36l-xml", "--rok", "2026"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "PYTANIE: czy w roku było zbycie składnika majątku" in wyjscie
    assert "poz. 36–37" in wyjscie


def test_zaliczka_nalezna_z_groszami_odmowa_bez_slowa_o_wplacie():
    zaliczki = _zaliczki()
    zaliczki[0] = pit36l_xml.ZaliczkaMiesiaca(8, _D("1806.50"), _D("1600"))
    zaliczki[1] = pit36l_xml.ZaliczkaMiesiaca(9, _D("1807.50"), _D("1600"))
    with pytest.raises(PodatkiError, match="grosze") as blad:
        pit36l_xml.pozycje(_dane(2026), zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")

    tresc = str(blad.value)
    assert "silnika zaliczek" in tresc
    assert "błąd w danych zaliczek" in tresc
    assert "podatki zaliczka" in tresc
    assert "zaokrągla" not in tresc
    assert "wpłat" not in tresc
    assert "ewidencji" not in tresc


def test_strata_z_lat_wpisana_w_poz_38_i_39_dla_wzoru_21():
    # Strata 50 000 zł odliczona za 2026: poz. 38 (źródło, tekst) i poz. 39 (kwota) są
    # w zeznaniu, a podstawa poz. 50 = dochód − składka − strata. Wzór (21), rok 2026.
    dane = _dane(
        2026,
        dochod_roczny=_D("80000.00"),
        przychod_roczny=_D("80000.00"),
        koszty_roczne=_D("0.00"),
        skladka_zdrowotna_roczna=_D("0.00"),
        skladka_zdrowotna_zaplacona_w_roku=_D("0.00"),
        odliczenie_skladki_zdrowotnej=_D("0.00"),
        strata_odliczona=_D("50000.00"),
        podstawa_przed_strata=_D("80000"),
        podstawa_opodatkowania=_D("30000"),
        podatek_nalezny_roczny=_D("5700"),
        zaliczki_nalezne_rocznie=_D("5700"),
        zaliczki_zaplacone_rocznie=_D("0"),
        kwota_do_doplaty=_D("5700"),
    )
    # Zaliczka należna za rok (5 700 zł) z jednej pozycji miesięcznej: niezmiennik
    # sumy zaliczek miesięcznych i narastająco za grudzień musi się zgadzać.
    zaliczki = [pit36l_xml.ZaliczkaMiesiaca(8, _D("5700"), _D("0"))] + [
        pit36l_xml.ZaliczkaMiesiaca(m, _D("0"), _D("0")) for m in range(9, 13)
    ]
    poz = pit36l_xml.pozycje(dane, zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    xml = pit36l_xml.buduj_xml(poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)

    assert _wartosc(xml, "P_39") == _D("50000")
    assert etree.fromstring(xml).find("{*}PozycjeSzczegolowe/{*}P_38").text == "pozarolnicza działalność gospodarcza"
    assert _wartosc(xml, "P_50") == _D("30000")
    assert _wartosc(xml, "P_73") == _D("30000")
    assert _wartosc(xml, "P_81") == _D("5700")


def test_strata_z_lat_odmowa_dla_wzoru_bez_zweryfikowanych_pozycji(monkeypatch):
    # Wzór bez zweryfikowanych pozycji straty (flaga `False`) odmawia zeznania z odliczeniem:
    # nie wpisuje zgadniętych pozycji 38 i 39, a komunikat mówi, dlaczego.
    from eliczydlo.podatki.wzory_pit36l import WzorPit36L

    wzor = wzor_dla_roku(2026)
    bez = WzorPit36L(**{**wzor.__dict__, "pozycje_straty_zweryfikowane": False})
    monkeypatch.setattr(pit36l_xml, "wzor_dla_roku", lambda rok: bez)
    dane = _dane(2026, strata_odliczona=_D("50000.00"), dochod_roczny=_D("80000.00"))
    with pytest.raises(PodatkiError, match="nie są sprawdzone"):
        pit36l_xml.pozycje(dane, _zaliczki(), stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")


# --- łańcuch na bazie testowej: KPiR -> silnik -> XML ------------------------
#
# Zaliczek nie składam ręcznie: wpisy KPiR przechodzą przez `pit36l_roczny.wylicz`
# i `pit36l_xml.zaliczki_miesieczne` (ten sam łańcuch co usługa zeznania), a
# `buduj_xml` waliduje wynik XSD wzoru roku i rzuca wyjątkiem, zanim powstanie
# plik. Liniowy 19 %, bez składki zdrowotnej (brak wpłat, odliczenie 0).


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_profil_vat(polaczenie, kod_urzedu_skarbowego="0202")
    yield polaczenie
    polaczenie.close()


def _zaplac_zaliczke(conn: sqlite3.Connection, okres: str, dzien: date, kwota: str) -> None:
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=dzien,
        okres=okres,
        kwota=_D(kwota),
    )


def _ksiega_2026(conn: sqlite3.Connection, zdarzenia: list[tuple[str, str]]) -> None:
    """Rok 2026 jak w księdze: zerowy remanent początkowy datowany na pierwszy dzień
    najwcześniejszego miesiąca wpisów (ten miesiąc ustala start roku, `miesiac_startowy_roku`),
    wpisy w kolejności (kwota dodatnia to przychód, ujemna to koszt), wszystkie
    miesiące zamknięte i zerowy remanent końcowy. Tego wymaga `pit36l_roczny.wylicz`."""
    start = min(miesiac for miesiac, _ in zdarzenia)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date.fromisoformat(f"{start}-01"), wartosc=_D("0")
    )
    for nr, (miesiac, kwota) in enumerate(zdarzenia, start=1):
        if _D(kwota) > 0:
            _przychod(conn, miesiac, kwota, nr)
        else:
            zasiej_koszt_kpir(conn, miesiac, -_D(kwota))
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=_D("0")
    )


def _zeznanie_z_bazy(
    conn: sqlite3.Connection,
    *,
    od_dzialalnosci: date | None = date(2026, 1, 1),
    data_zakonczenia: date | None = None,
) -> tuple[DaneRoczneP36L, tuple[pit36l_xml.ZaliczkaMiesiaca, ...], bytes]:
    dane = pit36l_roczny.wylicz(
        conn, 2026, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia
    )
    zaliczki = pit36l_xml.zaliczki_miesieczne(
        conn, 2026, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia
    )
    stawka = stawki.pobierz_modul_stawek(2026).PIT_LINIOWY_STAWKA
    poz = pit36l_xml.pozycje(
        dane,
        zaliczki,
        stawka_pit=stawka,
        sposob_zaliczek=pit36l_xml.sposob_zaliczek_roku(conn, 2026, od_dzialalnosci),
    )
    xml = pit36l_xml.buduj_xml(
        poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE
    )
    return dane, zaliczki, xml


def test_strata_w_srodku_roku_zaliczki_950_0_0_0_570_i_xml_przechodzi_xsd(conn):
    # Przykład kontrolny: dochód narastająco VIII 5 000, IX −3 000 (koszt 8 000
    # w IX), X 2 000, XI 3 000, XII 8 000. Ręcznie, 19 %: podatek narastająco
    # 950, 0, 380, 570, 1 520. Zaliczka miesiąca to max(0; podatek − suma należnych):
    # 950, 0, 0, 0, 570. Suma należnych 1 520 równa się podatkowi za rok.
    _ksiega_2026(
        conn,
        [
            ("2026-08", "5000"),
            ("2026-09", "-8000"),
            ("2026-10", "5000"),
            ("2026-11", "1000"),
            ("2026-12", "5000"),
        ],
    )

    dane, zaliczki, xml = _zeznanie_z_bazy(conn)

    assert dane.podatek_nalezny_roczny == _D("1520")
    assert dane.zaliczki_nalezne_rocznie == _D("1520")
    assert [(z.miesiac, z.nalezna, z.zaplacona) for z in zaliczki] == [
        (8, _D("950"), _D("0")),
        (9, _D("0"), _D("0")),
        (10, _D("0"), _D("0")),
        (11, _D("0"), _D("0")),
        (12, _D("570"), _D("0")),
    ]
    assert all(z.nalezna >= 0 for z in zaliczki)
    assert [_wartosc(xml, poz) for poz in ("P_110", "P_111", "P_112", "P_113", "P_114")] == [
        _D("950"),
        _D("0"),
        _D("0"),
        _D("0"),
        _D("570"),
    ]
    assert _wartosc(xml, "P_115") == _D("1520")
    assert _wartosc(xml, "P_83") == _D("0")
    assert _wartosc(xml, "P_145") == _D("1520")
    assert etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_109") == []


def test_rok_od_sierpnia_zaliczki_od_pierwszego_wpisu_i_wplata_za_sierpien(conn):
    # Rok rozpoczęty w trakcie (start VIII, bez wpisów VII): dochód 5 000 co miesiąc.
    # Podatek narastająco 950, 1 900, 2 850, 3 800, 4 750; zaliczka 950 co miesiąc,
    # suma 4 750. Wpłata 950 ZA VIII, dnia 20.09: do zapłaty zostaje 3 800.
    _ksiega_2026(
        conn,
        [
            ("2026-08", "5000"),
            ("2026-09", "5000"),
            ("2026-10", "5000"),
            ("2026-11", "5000"),
            ("2026-12", "5000"),
        ],
    )
    _zaplac_zaliczke(conn, "2026-08", date(2026, 9, 20), "950")

    dane, zaliczki, xml = _zeznanie_z_bazy(conn)

    assert [(z.miesiac, z.nalezna, z.zaplacona) for z in zaliczki] == [
        (8, _D("950"), _D("950")),
        (9, _D("950"), _D("0")),
        (10, _D("950"), _D("0")),
        (11, _D("950"), _D("0")),
        (12, _D("950"), _D("0")),
    ]
    assert dane.zaliczki_nalezne_rocznie == _D("4750")
    assert [_wartosc(xml, poz) for poz in ("P_110", "P_111", "P_112", "P_113", "P_114")] == [
        _D("950")
    ] * 5
    assert _wartosc(xml, "P_131") == _D("950")
    assert _wartosc(xml, "P_115") == _D("4750")
    assert _wartosc(xml, "P_137") == _D("950")
    assert _wartosc(xml, "P_145") == _D("3800")
    assert etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_109") == []
    assert etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_130") == []


def test_strata_pod_koniec_roku_suma_naleznych_nie_spada_do_podatku_i_nadplata_w_p146(conn):
    # Strata w IX, potem dochód narastająco spada poniżej szczytu sumy należnych:
    # VIII +5 000, IX −8 000, X +5 000, XI +1 000, XII −1 000. Dochód narastająco
    # 5 000, −3 000, 2 000, 3 000, 2 000; podatek 950, 0, 380, 570, 380. Suma
    # należnych zostaje 950 (art. 44 ust. 3f: miesiąc ze stratą nie zmniejsza sumy).
    # Wpłata 950 ZA VIII. Nadpłata 950 − 380 = 570 (poz. 84 i 146).
    _ksiega_2026(
        conn,
        [
            ("2026-08", "5000"),
            ("2026-09", "-8000"),
            ("2026-10", "5000"),
            ("2026-11", "1000"),
            ("2026-12", "-1000"),
        ],
    )
    _zaplac_zaliczke(conn, "2026-08", date(2026, 9, 20), "950")

    dane, zaliczki, xml = _zeznanie_z_bazy(conn)

    assert dane.podatek_nalezny_roczny == _D("380")
    assert dane.zaliczki_nalezne_rocznie == _D("950")
    assert [z.nalezna for z in zaliczki] == [_D("950"), _D("0"), _D("0"), _D("0"), _D("0")]
    assert _wartosc(xml, "P_81") == _D("380")
    assert _wartosc(xml, "P_82") == _D("950")
    assert _wartosc(xml, "P_84") == _D("570")
    assert _wartosc(xml, "P_146") == _D("570")
    assert etree.fromstring(xml).findall("{*}PozycjeSzczegolowe/{*}P_145") == []

    silnik = deklaracja.wylicz_narastajaco(conn, "2026-08", "2026-12", rok=2026)
    assert (silnik.zaliczki_nalezne_narastajaco, silnik.zaliczka_narastajaco) == (
        _D("950"),
        _D("380"),
    )


def test_strata_roku_z_ksiag_zeznanie_powstaje_ze_strata_w_poz_31(conn):
    # Sierpień +5 000, wrzesień −8 000: dochód roku −3 000 zł. Zaliczka sierpnia 950 zł
    # zostaje w sumie należnych (art. 44 ust. 3f), a podatek za rok wynosi zero. Poz. 30
    # to zero, poz. 31 to 3 000 zł, poz. 84 pokazuje nadwyżkę zaliczek nad podatkiem.
    _ksiega_2026(
        conn,
        [
            ("2026-08", "5000"),
            ("2026-09", "-8000"),
        ],
    )

    dane, zaliczki, xml = _zeznanie_z_bazy(conn)

    assert dane.dochod_roczny == _D("-3000")
    assert dane.podatek_nalezny_roczny == _D("0")
    assert _wartosc(xml, "P_30") == _D("0")
    assert _wartosc(xml, "P_31") == _D("3000")
    assert _wartosc(xml, "P_82") == _D("950")
    assert _wartosc(xml, "P_84") == _D("950")
    assert _wartosc(xml, "P_81") == _D("0")
    assert _wartosc(xml, "P_145") == _D("0")
# --- sposób zaliczek w zeznaniu (art. 44 ust. 3i i 6d ustawy o PIT) ----------------------


def _profil_sposob(conn: sqlite3.Connection, sposob: str | None, wczesniejsza_dzialalnosc: bool | None = None) -> None:
    # Profil obejmujący 1.01.2026 zakłada już fixtura; drugi profil na ten sam dzień odrzuca
    # trigger nakładania, więc sposob zaliczek ustawia się w istniejącym wierszu.
    obejmujace = conn.execute(
        "SELECT COUNT(*) FROM profil_podatkowy WHERE obowiazuje_od <= '2026-01-01' "
        "AND (obowiazuje_do IS NULL OR obowiazuje_do >= '2026-01-01')"
    ).fetchone()[0]
    if obejmujace:
        conn.execute(
            "UPDATE profil_podatkowy SET zaliczki_sposob = ?, wczesniejsza_dzialalnosc = ? "
            "WHERE obowiazuje_od <= '2026-01-01' AND (obowiazuje_do IS NULL OR obowiazuje_do >= '2026-01-01')",
            (sposob, None if wczesniejsza_dzialalnosc is None else int(wczesniejsza_dzialalnosc)),
        )
        return
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        zaliczki_sposob=sposob,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
    )


def _ksiega_sierpien_grudzien(conn: sqlite3.Connection) -> None:
    _ksiega_2026(
        conn,
        [(m, "5000") for m in ("2026-08", "2026-09", "2026-10", "2026-11", "2026-12")],
    )


def test_zaliczki_kwartalne_zaznaczone_w_p17_przed_poz_28_i_raty_za_kwartaly(conn):
    # Pierwszy rok działalności, więc kwartalne przysługują bez badania limitu. Dochód 5 000 zł
    # co miesiąc: narastająco 10 000 zł w IX i 25 000 zł w XII. Podatek 19 %: 1 900 zł i 4 750 zł,
    # czyli raty kwartalne 1 900 zł za IX i 4 750 − 1 900 = 2 850 zł za XII.
    _profil_sposob(conn, "kwartalne", wczesniejsza_dzialalnosc=False)
    _ksiega_sierpien_grudzien(conn)

    dane, zaliczki, xml = _zeznanie_z_bazy(conn)

    assert [(z.miesiac, z.nalezna) for z in zaliczki] == [
        (8, _D("0")),
        (9, _D("1900")),
        (10, _D("0")),
        (11, _D("0")),
        (12, _D("2850")),
    ]
    assert dane.podatek_nalezny_roczny == _D("4750")
    szczegoly = etree.fromstring(xml).find("{*}PozycjeSzczegolowe")
    # Schemat wymaga, żeby wybór P_17 stał przed P_28; sprawdza to też walidacja XSD w `buduj_xml`.
    assert [e.tag.split("}")[1] for e in szczegoly][:2] == ["P_17", "P_28"]
    assert szczegoly.find("{*}P_17").text == "1"
    assert szczegoly.find("{*}P_18") is None
    assert _wartosc(xml, "P_111") == _D("1900")
    assert _wartosc(xml, "P_114") == _D("2850")


def test_zaliczki_uproszczone_zaznaczone_w_p18_i_stale_jedna_dwunasta_podatku(conn):
    # Zeznanie za 2025: dochód 120 000 zł, więc 19 % × 120 000 zł / 12 = 1 900 zł co miesiąc.
    # Pięć miesięcy daje 9 500 zł należnych przy podatku rocznym 4 750 zł.
    _profil_sposob(conn, "uproszczone")
    zaliczki_sposob.zapisz_podstawe(conn, rok=2026, dochod_r1=Decimal("120000"), dochod_r2=None)
    _ksiega_sierpien_grudzien(conn)

    dane, zaliczki, xml = _zeznanie_z_bazy(conn, od_dzialalnosci=date(2020, 1, 1))

    assert [z.nalezna for z in zaliczki] == [_D("1900")] * 5
    assert dane.zaliczki_nalezne_rocznie == _D("9500")
    szczegoly = etree.fromstring(xml).find("{*}PozycjeSzczegolowe")
    assert szczegoly.find("{*}P_18").text == "1"
    assert szczegoly.find("{*}P_17") is None
    assert [_wartosc(xml, p) for p in ("P_110", "P_111", "P_112", "P_113", "P_114")] == [
        _D("1900")
    ] * 5


@pytest.fixture
def conn_zamkniety_w_czerwcu(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "zamkniety_w_czerwcu.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_zamkniecie_w_czerwcu_zaliczki_do_grudnia_z_zerami_po_zakonczeniu_i_xml_przechodzi_xsd(
    conn_zamkniety_w_czerwcu,
):
    """Działalność zakończona 30.06: lista zaliczek ma wiersze od I do XII, a VII–XII są zerowe (nic nie
    przybywa do należnych po zakończeniu). XSD wzoru 2026 (PIT-36L(21) v2-0E) nie wymaga wierszy po
    zakończeniu: grupy miesięczne są opcjonalne (`minOccurs="0"`). Gdy grupa XII jest obecna, P_114 i P_135
    są wymagane, więc kod wpisuje wszystkie dwanaście miesięcy, a zera po zakończeniu są dopuszczalne.
    `buduj_xml` waliduje XSD przed zwróceniem pliku, więc samo wywołanie dowodzi zgodności."""
    conn = conn_zamkniety_w_czerwcu
    _dzialalnosc_zakonczona_w_czerwcu(conn, 2026, forma="liniowy")

    dane, zaliczki, xml = _zeznanie_z_bazy(conn)

    assert [z.miesiac for z in zaliczki] == list(range(1, 13))
    assert all(z.nalezna == _D("0") and z.zaplacona == _D("0") for z in zaliczki if z.miesiac >= 7)
    assert sum((z.nalezna for z in zaliczki), _D("0")) == dane.zaliczki_nalezne_rocznie
    # Wiersze po zakończeniu (VII–XII) są w XML jako zera: należna P_109–P_114, zapłacona P_130–P_135.
    for poz in ("P_109", "P_110", "P_111", "P_112", "P_113", "P_114", "P_130", "P_131", "P_132", "P_133", "P_134", "P_135"):
        assert _wartosc(xml, poz) == _D("0")


def test_zaliczki_miesieczne_nie_zglaszaja_sposobu_w_zeznaniu(conn):
    _ksiega_sierpien_grudzien(conn)

    _, _, xml = _zeznanie_z_bazy(conn)

    szczegoly = etree.fromstring(xml).find("{*}PozycjeSzczegolowe")
    assert szczegoly.find("{*}P_17") is None
    assert szczegoly.find("{*}P_18") is None


def test_usluga_zeznanie_kwartalne_przekazuje_rok_startu_z_konfiguracji(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    _profil_sposob(conn, "kwartalne", wczesniejsza_dzialalnosc=False)

    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)

    assert etree.fromstring(wynik.xml).find("{*}PozycjeSzczegolowe/{*}P_17").text == "1"


def test_skladki_spoleczne_zaplacone_w_poz_40_i_podstawa_po_nich():
    # JDG na pełnym ZUS: dochód 100 000 zł, składki społeczne zapłacone 19 000 zł (P_40), zdrowotna do odliczenia
    # 4 900 zł (P_41). Podstawa 100 000 − 19 000 − 4 900 = 76 100 zł (P_50, P_73); podatek 19 % = 14 459 zł (P_81).
    # Przed poprawką P_40 brakowało, P_50 wychodziło 95 100 zł i generator przerywał się na asercji podstawy.
    dane = _dane(
        2026,
        przychod_roczny=_D("100000.00"),
        koszty_roczne=_D("0"),
        dochod_roczny=_D("100000.00"),
        odliczenie_skladek_spolecznych=_D("19000.00"),
        skladka_zdrowotna_roczna=_D("4900.00"),
        skladka_zdrowotna_zaplacona_w_roku=_D("4900.00"),
        odliczenie_skladki_zdrowotnej=_D("4900.00"),
        dochod_po_odliczeniu=_D("76100.00"),
        podstawa_przed_strata=_D("76100"),
        podstawa_opodatkowania=_D("76100"),
        podatek_nalezny_roczny=_D("14459"),
        zaliczki_nalezne_rocznie=_D("14459"),
        zaliczki_zaplacone_rocznie=_D("14459"),
        kwota_do_doplaty=_D("0"),
    )
    zaliczki = [
        pit36l_xml.ZaliczkaMiesiaca(m, _D("1204" if m == 12 else "1205"), _D("1204" if m == 12 else "1205"))
        for m in range(1, 13)
    ]

    poz = pit36l_xml.pozycje(dane, zaliczki, stawka_pit=_D("0.19"), sposob_zaliczek="miesieczne")
    xml = pit36l_xml.buduj_xml(poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE)

    assert _wartosc(xml, "P_40") == _D("19000")
    assert _wartosc(xml, "P_41") == _D("4900")
    assert _wartosc(xml, "P_50") == _D("76100")
    assert _wartosc(xml, "P_73") == _D("76100")
    assert _wartosc(xml, "P_81") == _D("14459")


# --- brama zbycia bez atrapy: prawdziwa sprzedaż z ewidencji i z faktury ---------


def _srodek_w_ewidencji(conn: sqlite3.Connection) -> int:
    """Laptop 12 000 zł przyjęty 15.07.2026. Pierwszy odpis dopiero za sierpień,
    więc przed zbyciem w lipcu nie ma rat do zaksięgowania."""
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )


def test_brama_zbycia_bez_atrapy_widzi_sprzedaz_w_roku(jdg):
    # Ręcznie: sprzedaż 20.07.2026 za 15 000 zł bez faktury. Przychód 15 000 zł (kol. 10) i koszt
    # 12 000 zł (wartość niezamortyzowana, odpłatne zbycie) trafiają do wylaczenie_ze_skladki z rokiem 2026.
    _cfg, conn = jdg
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek = _srodek_w_ewidencji(conn)
    assert not pit36l_xml.zbycie_skladnika_w_roku(conn, 2026)

    srodki_trwale.zbadz_skladnik(
        conn,
        srodek,
        data_zbycia=date(2026, 7, 20),
        przyczyna="S",
        dokument="FV 1/07/2026",
        przychod=Decimal("15000"),
    )

    assert pit36l_xml.zbycie_skladnika_w_roku(conn, 2026)
    assert not pit36l_xml.zbycie_skladnika_w_roku(conn, 2025)
    assert not pit36l_xml.zbycie_skladnika_w_roku(conn, 2027)


def test_zbycie_za_fakture_bez_kosztu_jest_w_bramie(jdg):
    # Ręcznie: faktura sprzedaży 20.07.2026 za 15 000 zł jest już w KPiR (kol. 11). Przyczyna „K” nie
    # daje kosztu, więc zbycie nie zakłada wpisu KPiR i srodek_trwaly.kpir_wpis_zbycia_id zostaje puste.
    # Wyłączenie 15 000 zł z podstawy i poz. 36 PIT/B istnieją mimo to, więc brama musi odmówić.
    _cfg, conn = jdg
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    srodek = _srodek_w_ewidencji(conn)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-07",
        data_zdarzenia=date(2026, 7, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura FV 1/07/2026",
        kwota_netto=Decimal("15000"),
        nip_pracodawcow=[],
    )
    wpis_faktury = conn.execute(
        "SELECT id FROM kpir_wpis WHERE rok = 2026 AND miesiac = '2026-07' AND zrodlo_typ != 'remanent_poczatkowy'"
    ).fetchone()[0]

    srodki_trwale.zbadz_skladnik(
        conn,
        srodek,
        data_zbycia=date(2026, 7, 20),
        przyczyna="K",
        dokument="FV 1/07/2026",
        przychod_z_kpir_wpisu_id=wpis_faktury,
    )

    assert conn.execute("SELECT kpir_wpis_zbycia_id FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()[0] is None
    assert pit36l_xml.zbycie_skladnika_w_roku(conn, 2026)


def test_zbycie_w_roku_odmawia_zeznania_bez_pliku(jdg):
    cfg, conn = jdg

    def sprzedaz(c: sqlite3.Connection) -> None:
        srodki_trwale.zbadz_skladnik(
            c,
            _srodek_w_ewidencji(c),
            data_zbycia=date(2026, 7, 20),
            przyczyna="S",
            dokument="FV 1/07/2026",
            przychod=Decimal("15000"),
        )

    _zbuduj_rok_2026(conn, przed_zamknieciem=sprzedaz)

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


@pytest.mark.parametrize("ulga", ["ikze", "darowizna"])
def test_ulga_spoza_pit36l_odmawia_zeznania_bez_pliku(jdg, ulga):
    """Dwa przypadki z kwotami wpisanymi wprost, nic nie liczone: wpłata na IKZE 1 000,00 zł w 2026 r.
    (art. 26 ust. 1 pkt 2b) albo darowizna na kształcenie zawodowe 500,00 zł (art. 26 ust. 1 pkt 9 lit. d).
    PIT-36L żadnej z nich nie odlicza, więc zeznanie odmawia kodem podatki.pit36l_ulgi i plik XML nie powstaje.
    Przed poprawką zeznanie powstawało bez tych ulg i bez komunikatu, więc `pytest.raises` nie złapał odmowy."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    if ulga == "ikze":
        pit36_ulgi.dodaj_wplate_ikze(conn, 2026, data_wplaty="2026-06-15", kwota=_D("1000.00"))
    else:
        pit36_ulgi.dodaj_darowizne(
            conn,
            2026,
            rodzaj="ksztalcenia",
            nazwa_obdarowanego="Szkoła Testowa",
            identyfikator="1234567890",
            kraj="PL",
            kwota=_D("500.00"),
        )

    with pytest.raises(PodatkiError) as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    assert blad.value.kod == "podatki.pit36l_ulgi"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


def test_odmowa_ikze_mowi_o_art_30c_i_nie_zaleca_usuniecia_wpisu(jdg):
    """Liniowiec z wpłatą IKZE 1 000,00 zł. Ustawa pozwala to odliczyć (art. 30c ust. 2), program jeszcze nie, więc
    odmowa mówi, że ulgę rozlicza się poza programem. Usunięcie wpisu oddałoby zeznanie bez ulgi, czyli wyższy podatek
    o 190 zł (ręcznie: 19 % × 1 000 zł). Stary komunikat mówił „tej ulgi nie odlicza” i stawiał usunięcie wpisu
    obok rozliczenia poza programem jako równą drogę."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    pit36_ulgi.dodaj_wplate_ikze(conn, 2026, data_wplaty="2026-06-15", kwota=_D("1000.00"))

    with pytest.raises(PodatkiError) as blad:
        pit36l_roczny.wymagaj_bez_ulg(conn, 2026)

    tekst = str(blad.value)
    assert blad.value.kod == "podatki.pit36l_ulgi"
    assert "art. 30c ust. 2" in tekst
    assert "poza programem" in tekst
    assert "Usunięcie wpisu" in tekst and "wyższy podatek" in tekst
    assert "tej ulgi nie odlicza" not in tekst


def test_odmowa_darowizny_mowi_o_art_30c_ust_2(jdg):
    """Liniowiec z darowizną na kształcenie zawodowe 500,00 zł. Ustawa pozwala to odliczyć (art. 30c ust. 2), więc
    odmowa mówi to samo co przy IKZE. Ręcznie: 19 % × 500 zł = 95 zł różnicy w podatku bez ulgi."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    pit36_ulgi.dodaj_darowizne(
        conn,
        2026,
        rodzaj="ksztalcenia",
        nazwa_obdarowanego="Szkoła Testowa",
        identyfikator="1234567890",
        kraj="PL",
        kwota=_D("500.00"),
    )

    with pytest.raises(PodatkiError) as blad:
        pit36l_roczny.wymagaj_bez_ulg(conn, 2026)

    tekst = str(blad.value)
    assert "art. 30c ust. 2" in tekst
    assert "poza programem" in tekst
    assert "Usunięcie wpisu" in tekst and "wyższy podatek" in tekst
    assert "jej nie odlicza" not in tekst


def test_wydruk_i_dane_pit36l_odmawiaja_przy_ikze(jdg):
    """Ten sam wpis IKZE 1 000,00 zł: odmawiają także dane roczne i wydruk PIT-36L, nie tylko XML. Bez tej odmowy
    wydruk liniowca z IKZE wyszedłby z podatkiem bez ulgi i bez słowa."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    pit36_ulgi.dodaj_wplate_ikze(conn, 2026, data_wplaty="2026-06-15", kwota=_D("1000.00"))
    kontekst = kontekst_testowy("PIT-36L odmowa")

    with pytest.raises(PodatkiError) as dane:
        klienci_polecenia.pobierz_dane_pit36l_roczny(cfg, conn, 2026, kontekst=kontekst)
    assert dane.value.kod == "podatki.pit36l_ulgi"

    with pytest.raises(PodatkiError) as wydruk:
        klienci_polecenia.zapisz_wydruk_pit36l(cfg, conn, 2026, kontekst=kontekst)
    assert wydruk.value.kod == "podatki.pit36l_ulgi"


def test_kwartalna_zaliczka_za_marzec_po_koncu_lutego_wchodzi_do_naleznych_i_zaplaconych(conn):
    """PIT-36L liniowy, zaliczki kwartalne, działalność kończy się 28.02.2026, więc marzec jest miesiącem 3 kwartału
    po końcu (art. 44 ust. 3g i 3h ustawy o PIT). Ręcznie: przychód stycznia 20 000 zł, bez kosztów i bez składek
    społecznych wpłaconych w tym teście. Podatek liniowy 19 % × 20 000 zł = 3 800 zł. Zaliczka za I kwartał (marzec)
    3 800 zł, wpłacona 20.04.2026 (okres 2026-03). Oczekiwane: należne 3 800 zł, zapłacone 3 800 zł, dopłata 0 zł,
    nadpłata 0 zł. Zawyżenie o marcową zaliczkę dałoby nadpłatę 3 800 zł, więc różnica zaliczek należnych i zapłaconych
    rozstrzyga o błędzie."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _profil_sposob(conn, "kwartalne", False)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-01",
        data_zdarzenia=date(2026, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("20000"),
        nip_pracodawcow=[],
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("3800"),
    )
    for m in (1, 2):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=date(2026, 2, 28),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(2026, 2, 28)}),
        ze_spisu_zakonczenia=True,
    )

    dane = pit36l_roczny.wylicz(conn, 2026, od_dzialalnosci=date(2026, 1, 1), data_zakonczenia=date(2026, 2, 28))

    assert dane.zaliczki_zaplacone_rocznie == Decimal("3800")
    assert dane.zaliczki_nalezne_rocznie == Decimal("3800")
    assert dane.kwota_do_doplaty == Decimal("0")


def test_zeznanie_pit36l_xml_niesie_kwartalna_zaliczke_za_marzec_po_koncu_lutego(conn):
    """Ten sam scenariusz co w teście wyżej (liniowiec, koniec 28.02.2026, przychód 20 000 zł, zaliczka za marzec
    3 800 zł wpłacona 20.04). Ręcznie: 19 % × 20 000 zł = 3 800 zł. Oczekiwane: XML przechodzi XSD (`buduj_xml` waliduje),
    a zaliczka za marzec (miesiąc 3) jest w zaliczkach miesięcznych należna 3 800 zł i zapłacona 3 800 zł. Pozycje
    XML są w `_zeznanie_z_bazy`; porównanie dotyczy sumy zaliczek w zeznaniu, a nie pojedynczego pola XML, bo
    numery pozycji zależą od wzoru roku."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _profil_sposob(conn, "kwartalne", False)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-01",
        data_zdarzenia=date(2026, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("20000"),
        nip_pracodawcow=[],
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("3800"),
    )
    for m in (1, 2):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=date(2026, 2, 28),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(2026, 2, 28)}),
        ze_spisu_zakonczenia=True,
    )

    # Koniec działalności 28.02.2026 musi być podany wprost (jak w teście zaliczki wyżej): bez niego
    # koniec_dzialalnosci jest None, miesiące po remanencie dostają zero i marzec się gubi.
    dane, zaliczki, xml = _zeznanie_z_bazy(
        conn, od_dzialalnosci=date(2026, 1, 1), data_zakonczenia=date(2026, 2, 28)
    )

    marzec = next(z for z in zaliczki if z.miesiac == 3)
    assert marzec.nalezna == Decimal("3800")
    # Luty to koniec działalności, ale zaliczka kwartalna leży w marcu: w lutym należna jest zero.
    luty = next(z for z in zaliczki if z.miesiac == 2)
    assert luty.nalezna == Decimal("0")
    assert marzec.zaplacona == Decimal("3800")
    assert sum((z.nalezna for z in zaliczki), Decimal("0")) == dane.zaliczki_nalezne_rocznie
    assert WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / wzor_dla_roku(2026).plik_xsd).waliduj(xml).ok


def test_zawieszony_kwartal_zaliczka_za_marzec_po_koncu_lutego_jest_zero(conn):
    """PIT-36L liniowy, zaliczki kwartalne, koniec działalności 28.02.2026, a cały I kwartał zawieszony (art. 44 ust. 10
ustawy o PIT). Przychód stycznia 20 000 zł, bez kosztów. Zawieszony kwartał nie niesie zaliczki, więc za marzec należne
0 zł i za rok 0 zł. Ręcznie: 19 % × 20 000 zł = 3 800 zł byłoby zaliczką bez zawieszenia. Zgłoszone w recenzji: przed
poprawką zaliczka po końcu liczyła się mimo zawieszenia (3 800 zł). Tego nie uruchomiono."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _profil_sposob(conn, "kwartalne", False)
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-01",
        data_zdarzenia=date(2026, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("20000"),
        nip_pracodawcow=[],
    )
    for m in (1, 2):
        zamkniecie.zamknij_miesiac(conn, f"2026-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2026,
        data_spisu=date(2026, 2, 28),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(2026, 2, 28)}),
        ze_spisu_zakonczenia=True,
    )

    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) "
        "VALUES ('2026-01-01', '2026-03-31', 'test zawieszenia', 'krs')"
    )
    conn.commit()
    dane = pit36l_roczny.wylicz(conn, 2026, od_dzialalnosci=date(2026, 1, 1), data_zakonczenia=date(2026, 2, 28))

    assert dane.zaliczki_nalezne_rocznie == Decimal("0")
    zaliczki = pit36l_xml.zaliczki_miesieczne(
        conn, 2026, od_dzialalnosci=date(2026, 1, 1), data_zakonczenia=date(2026, 2, 28)
    )
    marzec = next(z for z in zaliczki if z.miesiac == 3)
    assert marzec.nalezna == Decimal("0")
