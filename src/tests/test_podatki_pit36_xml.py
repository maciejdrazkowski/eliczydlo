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

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import (
    pit36_dane,
    pit36_ulgi,
    pit36_xml,
    pit36l_xml,
    profil as podatki_profil,
    wplaty,
    zaliczki_sposob,
)
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import kontekst_testowy, oznacz_podmiot, zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow
from tests.test_podatki_danina_solidarnosciowa import _wplac_zdrowotna

NIP_PODATNIKA = "1122003017"
NIP_MALZONKA = "1111111111"
NS_PIT36 = "{http://crd.gov.pl/wzor/2026/10/13/14405/}"
NS_PIT_O = "{http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO3X/}"
ROK = 2026


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    zasiej_pit11_bez_wyplat(polaczenie, rok=ROK)
    yield polaczenie
    polaczenie.close()


def _profil_skala(
    conn: sqlite3.Connection, zaliczki_sposob: str | None = None, wczesniejsza_dzialalnosc: bool | None = None
) -> None:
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
        zaliczki_sposob=zaliczki_sposob,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
    )


def _faktura_kosztowa(conn: sqlite3.Connection, miesiac: str, netto: str, nr: int) -> None:
    """Faktura zakupu zaksięgowana w koszty uzyskania (kol. 15), NIP-y fikcyjne."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', '9990001122', ?, ?, ?, ?, ?, 0.0, ?, 'PLN', 'x.xml', 'ok')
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


def _rok_z_przychodem(
    conn: sqlite3.Connection,
    przychod: str,
    koszty: str = "0",
    zaliczki_sposob: str | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
) -> None:
    """Pełny rok 2026 z jednym przychodem w styczniu i jednym kosztem: KPiR zamknięty,
    remanenty zerowe (kompletność roku, `waliduj_kompletnosc_roku`)."""
    _profil_skala(conn, zaliczki_sposob, wczesniejsza_dzialalnosc)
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


def _malzonek(
    przychod: str = "0", koszty: str = "0", skladki: str | None = "0", sposob_zaliczek: str | None = "miesieczne"
) -> pit36_xml.DaneMalzonkaP36:
    return pit36_xml.DaneMalzonkaP36(
        identyfikator=NIP_MALZONKA,
        rodzaj_identyfikatora="nip",
        imie="Anna",
        nazwisko="Testowa",
        data_urodzenia=date(1982, 3, 4),
        przychod=Decimal(przychod),
        koszty=Decimal(koszty),
        zaliczka_pobrana=Decimal("0"),
        skladki_spoleczne=None if skladki is None else Decimal(skladki),
        sposob_zaliczek=sposob_zaliczek,
    )


_BEZ_ULG = pit36_ulgi.UlgiZeznania(dzieci=(), ikze=(), darowizny=(), internet=None)


def _xml(
    conn: sqlite3.Connection,
    malzonek: pit36_xml.DaneMalzonkaP36 | None,
    od_dzialalnosci: date | None = None,
) -> bytes:
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK, od_dzialalnosci=od_dzialalnosci)
    obl = pit36_xml.wylicz(
        conn, ROK, zaliczki, malzonek=malzonek, ulgi=_BEZ_ULG, od_dzialalnosci=od_dzialalnosci
    )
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


def test_wspolne_rozliczenie_nieparzysta_polowa_zachowuje_grosze_w_poz_296(conn: sqlite3.Connection):
    # Łącznie 100 010 zł, połowa 50 005 zł (P_295). Podatek od połowy: 0,12 × 50 005 − 3 600 = 2 400,60 zł,
    # razy dwa: 4 801,20 zł w P_296 (z groszami). P_306 zaokrągla się raz, po ulgach: 4 801 zł.
    # Przed poprawką podatek od połowy był zaokrąglany do 2 401 zł, więc P_296 wychodziło 4 802,00.
    _rok_z_przychodem(conn, "100010.00")

    xml = _xml(conn, _malzonek())

    assert _pozycja(xml, "P_295") == "50005"
    assert _pozycja(xml, "P_296") == "4801.20"
    assert _pozycja(xml, "P_306") == "4801"


def test_rozliczenie_indywidualne_zachowuje_grosze_w_poz_296(conn: sqlite3.Connection):
    # Dochód 50 005 zł bez małżonka: 0,12 × 50 005 − 3 600 = 2 400,60 zł. P_296 = 2 400,60 zł, a P_306 = 2 401 zł.
    # Przed poprawką P_296 wychodziło 2 401,00 zł, bo podatek był zaokrąglany do złotego przed P_306.
    _rok_z_przychodem(conn, "50005.00")

    xml = _xml(conn, None)

    assert _pozycja(xml, "P_296") == "2400.60"
    assert _pozycja(xml, "P_306") == "2401"


def test_zwrot_z_ulgi_na_dzieci_wykazuje_p_414_i_p_416(conn: sqlite3.Connection):
    # Dochod 10 000 zł, podatek 0 (0,12 × 10 000 − 3 600 < 0). Jedno dziecko, 12 miesięcy: ulga 92,67 × 12 = 1 112,04 zł,
    # cała nadwyżką ponad podatek. Składka zdrowotna 100 zł × 12 = 1 200 zł (limit zwrotu, ust. 9).
    # Zwrot: min(1 112,04; 1 200) = 1 112,04 zł w P_418. P_414 = 1 200 zł, P_416 = 1 112,04 zł.
    # Przed poprawką P_414 i P_416 nie było w zeznaniu, a P_418 wychodziło samo.
    _rok_z_przychodem(conn, "10000.00")
    _wplac_zdrowotna(conn, ROK, "100.00")
    ulgi = pit36_ulgi.UlgiZeznania(dzieci=(_dziecko(),), ikze=(), darowizny=(), internet=None)
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(conn, ROK, zaliczki, malzonek=None, ulgi=ulgi, stan_cywilny=pit36_xml.STAN_INNY)
    xml = pit36_xml.buduj_xml(obl, _podatnik(), None, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE)

    assert _pozycja(xml, "P_414") == "1200.00"
    assert _pozycja(xml, "P_416") == "1112.04"
    assert _pozycja(xml, "P_418") == "1112.04"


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


def test_pesel_malzonka_wraca_z_baza_razem_z_rodzajem(conn: sqlite3.Connection):
    malzonek = dataclasses.replace(_malzonek(), identyfikator=PESEL_MALZONKA, rodzaj_identyfikatora="pesel")
    pit36_dane.zapisz(conn, ROK, pit36_dane.DanePitZeznania(adres=_podatnik().adres, malzonek=malzonek))

    assert pit36_dane.wczytaj(conn, ROK).malzonek == malzonek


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


PESEL_MALZONKA = "80010100109"  # suma kontrolna: 8,0,0,1,0,1,0,0,1,0 z wagami 1,3,7,9 -> cyfra 9


def test_malzonek_z_peselem_idzie_do_xml_jako_pesel(conn: sqlite3.Connection):
    # Pracownik bez działalności ma PESEL, a XSD bierze NIP albo PESEL. Element NIP z jedenastoma
    # cyframi odrzuca plik, więc PESEL idzie w elemencie PESEL, a NIP małżonka w XML nie ma wcale.
    _rok_z_przychodem(conn, "200000.00")
    malzonek = dataclasses.replace(_malzonek(), identyfikator=PESEL_MALZONKA, rodzaj_identyfikatora="pesel")

    korzen = etree.fromstring(_xml(conn, malzonek))

    wartosci = {etree.QName(e).localname: e.text for e in korzen.iter() if e.text in (PESEL_MALZONKA, NIP_MALZONKA)}
    assert wartosci == {"PESEL": PESEL_MALZONKA}


def _cfg(tmp_path) -> Konfiguracja:
    """Podmiot JDG z danymi fikcyjnymi: zapis zeznania z napisów żąda KPiR, czyli formy JDG."""
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_PODATNIKA, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1980, 1, 1)},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 13)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def test_pesel_malzonka_z_napisow_idzie_do_pit36_i_pit_o(tmp_path, conn: sqlite3.Connection):
    """Droga zapisu z napisów (okno, strona i CLI wołają tę samą funkcję): PESEL małżonka zapisany w
    zeznaniu wraca z bazą jako PESEL i trafia do XML jako PESEL, tak w PIT-36, jak w załączniku PIT/O.
    PIT/O powstaje dopiero z ulgą na dzieci u małżonka. Bez PESEL-u w tym elemencie XSD odrzuca plik."""
    _rok_z_przychodem(conn, "90000.00")
    uslugi_podatki.zapisz_dane_pit36_z_napisow(
        _cfg(tmp_path),
        conn,
        ROK,
        kontekst=kontekst_testowy("zeznanie PIT-36 w teście"),
        wojewodztwo="mazowieckie",
        powiat="Testowy",
        gmina="Testowa",
        miejscowosc="Testowo",
        kod_pocztowy="00-001",
        nr_domu="1",
        malzonek_nip=PESEL_MALZONKA,
        malzonek_imie="Anna",
        malzonek_nazwisko="Testowa",
        malzonek_data_urodzenia="1982-03-04",
        malzonek_przychod="0",
        malzonek_koszty="0",
        malzonek_zaliczka="0",
        malzonek_skladki_spoleczne="0",
        malzonek_sposob_zaliczek="miesieczne",
        stan_cywilny="malzenstwo_caly_rok",
    )
    malzonek = pit36_dane.wczytaj(conn, ROK).malzonek
    assert malzonek.identyfikator == PESEL_MALZONKA and malzonek.rodzaj_identyfikatora == "pesel"

    xml = _xml_z_ulgami(conn, malzonek, _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_MALZONEK),)))

    korzen = etree.fromstring(xml)
    pesele = [e.text for e in korzen.iter() if etree.QName(e).localname == "PESEL"]
    nipy = [e.text for e in korzen.iter() if etree.QName(e).localname == "NIP"]
    # Dwa elementy PESEL: małżonek w Podmiot2 zeznania PIT-36 i w Podmiot2 załącznika PIT/O.
    assert pesele == [PESEL_MALZONKA, PESEL_MALZONKA]
    assert PESEL_MALZONKA not in nipy
    assert len(korzen.findall(f".//{NS_PIT_O}Zalacznik_PIT_O")) == 1
    assert _pit_o_pozycja(xml, "P_51") == "1112.04"


@pytest.mark.parametrize("tekst, rodzaj", [(PESEL_MALZONKA, "pesel"), ("1122003017", "nip")])
def test_identyfikator_malzonka_przyjmuje_poprawne_numery(tekst, rodzaj):
    assert uslugi_podatki._identyfikator_malzonka(tekst) == (tekst, rodzaj)


@pytest.mark.parametrize("tekst", ["80010100108", "8001010010", "1122003018", "123", "80010100a09"])
def test_identyfikator_malzonka_odrzuca_zla_dlugosc_i_sume(tekst):
    with pytest.raises(NieprawidloweDaneError, match="NIP \\(10 cyfr\\) albo PESEL"):
        uslugi_podatki._identyfikator_malzonka(tekst)


def _ulgi(
    *,
    dzieci: tuple[pit36_ulgi.Dziecko, ...] = (),
    darowizny: tuple[pit36_ulgi.Darowizna, ...] = (),
    ikze: tuple[pit36_ulgi.WplataIkze, ...] = (),
) -> pit36_ulgi.UlgiZeznania:
    return pit36_ulgi.UlgiZeznania(dzieci=dzieci, ikze=ikze, darowizny=darowizny, internet=None)


def _dziecko(
    *,
    id: int = 1,
    data_urodzenia: date = date(2015, 5, 1),
    miesiace: int = 12,
    odlicza: str = pit36_ulgi.ODLICZA_PODATNIK,
    samotnie_wychowuje: bool | None = None,
    ma_orzeczenie: bool | None = None,
    pelnoletnie_ust6: int | None = None,
) -> pit36_ulgi.Dziecko:
    return pit36_ulgi.Dziecko(
        id=id,
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=data_urodzenia,
        pesel=None,
        miesiace=miesiace,
        odlicza=odlicza,
        samotnie_wychowuje=samotnie_wychowuje,
        ma_orzeczenie=ma_orzeczenie,
        pelnoletnie_ust6=pelnoletnie_ust6,
    )


def _xml_z_ulgami(
    conn: sqlite3.Connection,
    malzonek: pit36_xml.DaneMalzonkaP36 | None,
    ulgi: pit36_ulgi.UlgiZeznania,
) -> bytes:
    # Stan cywilny do progu ulgi program nie zgaduje, więc test podaje go wprost: ze wpisanym małżonkiem
    # `malzenstwo_caly_rok`, bez niego `inny`. Te same warunki sprawdza `wylicz`.
    stan = pit36_xml.STAN_MALZENSTWO if malzonek is not None else pit36_xml.STAN_INNY
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(conn, ROK, zaliczki, malzonek=malzonek, ulgi=ulgi, stan_cywilny=stan)
    return pit36_xml.buduj_xml(
        obl, _podatnik(), malzonek, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE
    )


def _pit_o_pozycja(xml: bytes, nazwa: str) -> str:
    korzen = etree.fromstring(xml)
    elementy = korzen.findall(f".//{NS_PIT_O}{nazwa}")
    assert len(elementy) == 1, f"{nazwa}: {len(elementy)} wystąpień"
    return elementy[0].text


def test_jedno_dziecko_caly_rok_daje_1112_04_i_odlicza_sie_od_podatku(conn: sqlite3.Connection):
    # 92,67 zł × 12 miesięcy = 1 112,04 zł (art. 27f ust. 2 pkt 1). Dochód 50 000 zł:
    # podatek 50 000 × 12 % − 3 600 = 2 400 zł, więc ulga mieści się w podatku.
    _rok_z_przychodem(conn, "50000.00")

    xml = _xml_z_ulgami(conn, None, _ulgi(dzieci=(_dziecko(),)))

    assert _pozycja(xml, "P_302") == "1112.04"
    assert _pozycja(xml, "P_304") == "1287.96"
    assert _pozycja(xml, "P_306") == "1288"
    assert _pit_o_pozycja(xml, "P_50") == "1112.04"
    assert _pit_o_pozycja(xml, "P_57") == "1112.04"
    assert _pit_o_pozycja(xml, "P_E7") == "1112.04"
    assert _pit_o_pozycja(xml, "P_E5") == "12"


@pytest.mark.parametrize(
    ("zdrowotna", "zwrot"),
    [("1000", "512.04"), ("300", "300.00")],
    ids=["limit_nieprzekroczony", "limit_zdrowotnej_obcina"],
)
def test_nadwyzka_ulgi_na_dzieci_wraca_jako_dodatkowy_zwrot_do_skladek(
    conn: sqlite3.Connection, zdrowotna: str, zwrot: str
):
    # Dochód 35 000 zł: podatek 35 000 × 12 % − 3 600 = 600 zł. Ulga na dziecko przez 12 miesięcy
    # 1 112,04 zł (art. 27f ust. 2 pkt 1), w podatku mieści się 600 zł (P_302), nadwyżka 512,04 zł.
    # Dodatkowy zwrot (art. 27f ust. 8–9) to min(nadwyżka, składki 0 zł + zdrowotna zapłacona w roku):
    # 512,04 zł przy 1 000 zł składki zdrowotnej, 300,00 zł przy 300 zł. Podatek do zapłaty 0 zł,
    # więc łączny zwrot (P_436) równa się dodatkowemu zwrotowi, a P_434 nie występuje. Pozycje P_433 (PODATEK DO
    # ZAPŁATY) i P_435 (NADPŁATA) to w schemacie XSD wybór, jedna z nich musi wystąpić: przy zerowym saldzie
    # program wpisuje P_433 = 0, a P_435 nie ma.
    _rok_z_przychodem(conn, "35000.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 2, 20),
        okres="2026-01",
        kwota=Decimal(zdrowotna),
    )

    xml = _xml_z_ulgami(conn, None, _ulgi(dzieci=(_dziecko(),)))

    korzen = etree.fromstring(xml)
    assert Decimal(_pozycja(xml, "P_302")) == Decimal("600")
    assert Decimal(_pozycja(xml, "P_418")) == Decimal(zwrot)
    assert Decimal(_pozycja(xml, "P_436")) == Decimal(zwrot)
    assert Decimal(_pozycja(xml, "P_433")) == Decimal("0")
    assert not korzen.findall(f".//{NS_PIT36}P_435")
    assert not korzen.findall(f".//{NS_PIT36}P_434")


def test_pozycje_zaliczek_wplat_i_dochodu_w_zeznaniu(conn: sqlite3.Connection):
    # Dochód 35 000 zł (przychód w styczniu, bez składek). Zaliczka PIT za marzec wpłacona 500 zł.
    # Ręcznie: P_330 (zapłacona w marcu) = 500, P_328 (zapłacona w styczniu) = 0, P_361 (suma wpłat) = 500,
    # P_419 (wpłaty łącznie, bez małżonka) = 500, P_210 (dochód po składkach) = 35 000. Bez wpłat składek
    # społecznych nie ma odliczenia, więc P_208 nie jest wpisywane. P_312 to należna za marzec z tego samego
    # źródła co zaliczki w zeznaniu, a P_340 to suma należnych miesięcy.
    _rok_z_przychodem(conn, "35000.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("500"),
    )
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    marzec = next(z for z in zaliczki if z.miesiac == 3)

    xml = _xml(conn, None)

    assert Decimal(_pozycja(xml, "P_312")) == marzec.nalezna
    assert Decimal(_pozycja(xml, "P_330")) == Decimal("500")
    assert Decimal(_pozycja(xml, "P_328")) == Decimal("0")
    assert Decimal(_pozycja(xml, "P_361")) == Decimal("500")
    assert Decimal(_pozycja(xml, "P_419")) == Decimal("500")
    # Podatek 600 zł minus wpłacone 500 zł: dopłata 100 zł, a nadpłaty (P_435) nie ma.
    assert Decimal(_pozycja(xml, "P_433")) == Decimal("100")
    _brak_pozycji(xml, "P_435")
    assert Decimal(_pozycja(xml, "P_210")) == Decimal("35000")
    assert Decimal(_pozycja(xml, "P_340")) == sum((z.nalezna for z in zaliczki), Decimal("0"))
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}P_208")


def test_ulga_na_dzieci_powyzej_progu_56000_nie_jest_wpisywana(conn: sqlite3.Connection):
    # Dochód 60 000 zł przekracza 56 000 zł przy braku małżonka, a podatnik nie wychowuje dziecka
    # samotnie, a dziecko nie ma orzeczenia: ulgi nie ma, więc nie ma PIT/O.
    _rok_z_przychodem(conn, "60000.00")

    xml = _xml_z_ulgami(conn, None, _ulgi(dzieci=(_dziecko(samotnie_wychowuje=False, ma_orzeczenie=False),)))

    assert not etree.fromstring(xml).findall(f".//{NS_PIT_O}Zalacznik_PIT_O")
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}P_302")


def test_jedno_dziecko_powyzej_56000_bez_wpisu_samotnosci_odmawia(conn: sqlite3.Connection):
    # Bez wpisu, czy podatnik samotnie wychowuje dziecko, program nie wie, czy próg to 56 000 czy 112 000 zł.
    _rok_z_przychodem(conn, "60000.00")

    with pytest.raises(PodatkiError, match="usun --rok") as blad:
        _xml_z_ulgami(conn, None, _ulgi(dzieci=(_dziecko(),)))
    assert blad.value.kod == "podatki.ulga_dziecko_brak_samotnosci"


def test_samotnie_wychowujacy_dostaje_ulge_do_112000(conn: sqlite3.Connection):
    # Dochód 60 000 zł bez małżonka, ale podatnik samotnie wychowuje dziecko (art. 27f ust. 2 pkt 1 lit. b
    # w zw. z art. 6 ust. 4c): próg 112 000 zł, więc ulga 1 112,04 zł. Podatek 60 000 × 12 % − 3 600 = 3 600 zł.
    _rok_z_przychodem(conn, "60000.00")

    xml = _xml_z_ulgami(conn, None, _ulgi(dzieci=(_dziecko(samotnie_wychowuje=True),)))

    assert _pozycja(xml, "P_302") == "1112.04"
    assert _pit_o_pozycja(xml, "P_50") == "1112.04"


def test_wspolne_rozliczenie_dziecko_u_malzonka_daje_ulge_w_poz_303(conn: sqlite3.Connection):
    # Dochód 90 000 zł + 0 zł: podstawa 90 000, połowa 45 000 zł → 45 000 × 12 % − 3 600 = 1 800 zł,
    # podatek wspólny 3 600 zł. Ulga 1 112,04 zł u małżonka (próg 112 000 zł łącznie).
    _rok_z_przychodem(conn, "90000.00")
    malzonek = _malzonek()

    xml = _xml_z_ulgami(conn, malzonek, _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_MALZONEK),)))

    assert _pozycja(xml, "P_303") == "1112.04"
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}P_302")
    assert _pozycja(xml, "P_306") == "2488"
    assert _pit_o_pozycja(xml, "P_51") == "1112.04"
    assert _pit_o_pozycja(xml, "P_58") == "1112.04"


def test_dziecko_u_malzonka_bez_malzonka_w_zeznaniu_odmawia(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "50000.00")
    ulgi = _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_MALZONEK),))

    with pytest.raises(PodatkiError, match="przypisana małżonkowi"):
        _xml_z_ulgami(conn, None, ulgi)


def test_pelnoletnie_bez_odpowiedzi_mowi_usun_wpis_i_dodaj_ponownie():
    """Wpis pełnoletniego dziecka bez odpowiedzi (`pelnoletnie_ust6` NULL) przy 12 miesiącach odmawia. Odpowiedź siedzi
    już we wpisie, więc komunikat mówi, żeby usunąć wpis i dodać go ponownie z odpowiedzią. Przed poprawką mówił tylko,
    żeby wpisać odpowiedź, a nie było jak poprawić wpisu, który już istnieje."""
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(id=1, data_urodzenia=date(2008, 6, 10), miesiace=12),),
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=_D("50000.00"),
            dochod_malzonka=_D("0"),
        )
    tekst = str(blad.value)
    assert "usuń wpis" in tekst
    assert "ponownie" in tekst


def test_dziecko_pelnoletnie_w_roku_odmawia_za_wiele_miesiecy(conn: sqlite3.Connection):
    # Urodzone 10.06.2008: 18 lat kończy 10.06.2026. Miesiące liczą się, gdy 1. dnia miesiąca
    # dziecko ma mniej niż 18 lat, czyli styczeń–czerwiec, 6 miesięcy. Dwanaście to błąd.
    _rok_z_przychodem(conn, "50000.00")
    dziecko = _dziecko(data_urodzenia=date(2008, 6, 10), miesiace=12)

    with pytest.raises(PodatkiError, match="6 miesiącach"):
        _xml_z_ulgami(conn, None, _ulgi(dzieci=(dziecko,)))


def test_darowizna_ponad_6_procent_dochodu_odmawia(conn: sqlite3.Connection):
    # 6 % z 50 000 zł = 3 000 zł; 3 001 zł przekracza limit (art. 26 ust. 1 pkt 9 i ust. 5).
    _rok_z_przychodem(conn, "50000.00")
    darowizna = pit36_ulgi.Darowizna(
        id=1,
        rodzaj="pozytku",
        nazwa_obdarowanego="Fundacja",
        identyfikator="1234567890",
        kraj="PL",
        kwota=Decimal("3001.00"),
    )

    with pytest.raises(PodatkiError, match="6 %"):
        _xml_z_ulgami(conn, None, _ulgi(darowizny=(darowizna,)))


def test_darowizna_w_limicie_idzie_do_poz_11_i_pozycji_odliczen(conn: sqlite3.Connection):
    # 1 000 zł darowizny (pkt 9 lit. a): dochód 49 000 zł, podatek 49 000 × 12 % − 3 600 = 2 280 zł.
    _rok_z_przychodem(conn, "50000.00")
    darowizna = pit36_ulgi.Darowizna(
        id=1,
        rodzaj="pozytku",
        nazwa_obdarowanego="Fundacja",
        identyfikator="1234567890",
        kraj="PL",
        kwota=Decimal("1000.00"),
    )

    xml = _xml_z_ulgami(conn, None, _ulgi(darowizny=(darowizna,)))

    assert _pozycja(xml, "P_212") == "1000.00"
    assert _pozycja(xml, "P_290") == "49000.00"
    assert _pozycja(xml, "P_306") == "2280"
    assert _pit_o_pozycja(xml, "P_11") == "1000.00"
    assert _pit_o_pozycja(xml, "P_42") == "1000.00"
    assert _pit_o_pozycja(xml, "P_D5") == "1000.00"


def test_dziecko_urodzone_w_roku_odmawia_za_miesiace_przed_urodzeniem():
    # Urodzone 15.11.2026: małoletnie są listopad i grudzień, czyli 2 miesiące. Dwanaście to błąd, bo przed
    # urodzeniem nie było władzy rodzicielskiej (art. 27f ust. 2). Przed poprawką program przyjmował 12 miesięcy.
    with pytest.raises(PodatkiError, match="w 2 miesiącach") as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(data_urodzenia=date(2026, 11, 15), miesiace=12),),
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("50000"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_miesiace"


def test_dziecko_urodzone_w_roku_dostaje_ulge_za_miesiace_od_urodzenia():
    # Urodzone 15.11.2026, 2 miesiące: 92,67 × 2 = 185,34 zł (art. 27f ust. 1 i 2).
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(data_urodzenia=date(2026, 11, 15), miesiace=2),),
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("50000"),
        dochod_malzonka=Decimal("0"),
    )
    assert ulga.przysluguje_podatnik == Decimal("185.34")


def test_darowizna_odrebna_nie_wchodzi_do_limitu_6_procent(conn: sqlite3.Connection):
    # Dochód 50 000 zł, darowizna z odrębnej ustawy 10 000 zł (P_21). Limit 6 % (3 000 zł) dotyczy tylko
    # art. 26 ust. 1 pkt 9 lit. a–e, więc nie ma odmowy. Ręcznie: dochód po odliczeniu 50 000 − 10 000 = 40 000 zł,
    # podatek 40 000 × 12 % − 3 600 = 1 200 zł. Przed poprawką suma 10 000 zł przekraczała 3 000 zł i program odmawiał.
    _rok_z_przychodem(conn, "50000.00")
    darowizna = pit36_ulgi.Darowizna(
        id=1,
        rodzaj="odrebna",
        nazwa_obdarowanego="Parafia",
        identyfikator="1234567890",
        kraj="PL",
        kwota=Decimal("10000.00"),
    )

    xml = _xml_z_ulgami(conn, None, _ulgi(darowizny=(darowizna,)))

    assert _pit_o_pozycja(xml, "P_21") == "10000.00"
    assert _pozycja(xml, "P_290") == "40000.00"
    assert _pozycja(xml, "P_306") == "1200"


def test_ulga_dzieci_kolejnosc_stawek_i_suma_dla_czterech_dzieci():
    # Cztery dzieci po 12 miesięcy, od najstarszego: 92,67, 92,67, 166,67, 225 zł miesięcznie.
    # Roczne: 1 112,04 + 1 112,04 + 2 000,04 + 2 700,00 = 6 924,12 zł (art. 27f ust. 2 pkt 3).
    dzieci = tuple(
        _dziecko(id=i, data_urodzenia=date(2010 + i, 1, 1), miesiace=12) for i in range(4)
    )
    ulga = pit36_ulgi.ulga_na_dzieci(
        dzieci,
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("50000"),
        dochod_malzonka=Decimal("0"),
    )

    assert [o.kwota_roczna for o in ulga.dzieci] == [
        Decimal("1112.04"),
        Decimal("1112.04"),
        Decimal("2000.04"),
        Decimal("2700.00"),
    ]
    assert ulga.przysluguje_podatnik == Decimal("6924.12")


def test_ulga_dzieci_powyzej_progu_malzenskiego_wylacza_cala_ulge():
    # Łącznie 112 000,01 zł ponad progiem 112 000 zł: nie ma ulgi nawet dla jednego dziecka.
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(ma_orzeczenie=False),),
        rok=ROK,
        malzonek_wpisany=True,
        dochod_podatnika=Decimal("100000.01"),
        dochod_malzonka=Decimal("12000"),
    )

    assert ulga.przysluguje_podatnik == Decimal("0")
    assert ulga.dzieci == ()


def test_jedno_dziecko_powyzej_progu_bez_orzeczenia_odmawia():
    # Dochód 112 000,01 zł łącznie: bez wpisu orzeczenia (art. 27f ust. 2e) nie wiadomo, czy próg w ogóle jest.
    with pytest.raises(PodatkiError, match="--ma-orzeczenie") as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(),),
            rok=ROK,
            malzonek_wpisany=True,
            dochod_podatnika=Decimal("100000.01"),
            dochod_malzonka=Decimal("12000"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_brak_orzeczenia"


def test_dziecko_z_orzeczeniem_nie_ma_progu_dochodu():
    # Art. 27f ust. 2e: przy orzeczeniu z art. 26 ust. 7d limit nie dotyczy podatnika ani małżonka.
    # 150 000 zł łącznie, jedno dziecko po 12 miesięcy: 1 112,04 zł.
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(ma_orzeczenie=True),),
        rok=ROK,
        malzonek_wpisany=True,
        dochod_podatnika=Decimal("100000"),
        dochod_malzonka=Decimal("50000"),
    )

    assert ulga.przysluguje_podatnik == Decimal("1112.04")


def test_powyzej_112000_bez_wpisu_samotnosci_pyta_tylko_o_orzeczenie():
    # 150 000 zł bez małżonka: powyżej 112 000 zł ulgi nie ma ani dla samotnie wychowującego, ani dla
    # pozostałych, więc brak wpisu o samotności nie jest odmową. Orzeczenie „nie” daje ulgę 0.
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(ma_orzeczenie=False),),
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("150000"),
        dochod_malzonka=Decimal("0"),
    )

    assert ulga.przysluguje_podatnik == Decimal("0")
    assert ulga.dzieci == ()


def test_jedno_dziecko_rozdzielone_miesiacami_liczy_prog_raz():
    # Jedno dziecko w dwóch wpisach po 6 miesięcy, u podatnika i małżonka. Łącznie 112 000,01 zł ponad progiem
    # 112 000 zł. Próg dotyczy dziecka, a nie wpisu, więc dwa wpisy nie dzielą progu; bez orzeczenia odmowa.
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(id=1, miesiace=6), _dziecko(id=2, miesiace=6, odlicza=pit36_ulgi.ODLICZA_MALZONEK)),
            rok=ROK,
            malzonek_wpisany=True,
            dochod_podatnika=Decimal("100000.01"),
            dochod_malzonka=Decimal("12000"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_brak_orzeczenia"


def test_podzial_miesiecy_miedzy_podatnika_i_malzonka_daje_ulge_kazdemu():
    # 6 miesięcy u podatnika i 6 u małżonka, łącznie 90 000 zł (poniżej 112 000 zł): 92,67 × 6 = 556,02 zł
    # każdemu z rodziców, bez odmowy i bez progu do rozstrzygania.
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(id=1, miesiace=6), _dziecko(id=2, miesiace=6, odlicza=pit36_ulgi.ODLICZA_MALZONEK)),
        rok=ROK,
        malzonek_wpisany=True,
        dochod_podatnika=Decimal("90000"),
        dochod_malzonka=Decimal("0"),
    )

    assert ulga.przysluguje_podatnik == Decimal("556.02")
    assert ulga.przysluguje_malzonek == Decimal("556.02")


def test_dwa_wpisy_tego_samego_rodzica_po_6_miesiecy_odmawiaja():
    # 6 + 6 miesięcy u podatnika to 12 miesięcy za jednego rodzica. Ulga za każdy miesiąc liczy się raz, więc
    # program nie sumuje dwóch wpisów tego samego rodzica, choć miesiące mieszczą się w małoletności.
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(id=1, miesiace=6), _dziecko(id=2, miesiace=6)),
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("50000"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_dubel"


def test_ten_sam_wpis_dwa_razy_na_pelny_rok_odmawia_zamiast_podwajac_ulge():
    # To samo dziecko dwa razy u podatnika po 12 miesięcy: ulga 2 224,08 zł byłaby podwójna, więc program
    # odmawia i nie wybiera wpisu.
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(id=1, ma_orzeczenie=False), _dziecko(id=2, ma_orzeczenie=False)),
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("150000"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_dubel"


def test_sprzeczne_wpisy_tego_samego_dziecka_o_orzeczenie_odmawiaja():
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            (
                _dziecko(id=1, miesiace=6, ma_orzeczenie=True),
                _dziecko(id=2, miesiace=6, ma_orzeczenie=False, odlicza=pit36_ulgi.ODLICZA_MALZONEK),
            ),
            rok=ROK,
            malzonek_wpisany=True,
            dochod_podatnika=Decimal("50000"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_wpisy_sprzeczne"


def test_drugi_wpis_tego_samego_dziecka_na_pelny_rok_odmawia_bez_zapisu(conn: sqlite3.Connection):
    # Dodanie tego samego dziecka drugi raz na 12 miesięcy: odmowa przed zapisem, w bazie zostaje jeden wiersz.
    dane = dict(
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia="2015-05-01",
        pesel=None,
        miesiace=12,
        odlicza=pit36_ulgi.ODLICZA_PODATNIK,
        ma_orzeczenie=False,
    )
    pit36_ulgi.dodaj_dziecko(conn, ROK, **dane)

    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.dodaj_dziecko(conn, ROK, **dane)

    assert blad.value.kod == "podatki.ulga_dziecko_dubel"
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_dziecko WHERE rok = ?", (ROK,)).fetchone()[0] == 1


def test_dziecko_rozdzielone_miesiacami_to_jedno_dziecko_w_p48(conn: sqlite3.Connection):
    # Jedno dziecko w dwóch wpisach po 6 miesięcy: podatnik i małżonek. P_48 to liczba dzieci (1), a każdy
    # rodzic odlicza 92,67 × 6 = 556,02 zł. Łącznie 90 000 zł, więc próg 112 000 zł nie wchodzi w grę.
    _rok_z_przychodem(conn, "90000.00")

    xml = _xml_z_ulgami(
        conn,
        _malzonek(),
        _ulgi(dzieci=(_dziecko(id=1, miesiace=6), _dziecko(id=2, miesiace=6, odlicza=pit36_ulgi.ODLICZA_MALZONEK))),
    )

    assert _pit_o_pozycja(xml, "P_48") == "1"
    assert _pit_o_pozycja(xml, "P_50") == "556.02"
    assert _pit_o_pozycja(xml, "P_51") == "556.02"
    assert len(etree.fromstring(xml).findall(f".//{NS_PIT_O}P_E")) == 1


_PESEL_PIERWSZEGO = "44051401458"
_PESEL_DRUGIEGO = "02070803628"


def test_dziecko_z_peselem_rozdzielone_daje_jeden_wiersz_p_e(conn: sqlite3.Connection):
    # Dwa wpisy z tym samym PESEL-em, u podatnika i u małżonka, to jedno dziecko. XSD wymaga unikalnego P_E1,
    # więc jest jeden wiersz P_E z dwiema parami kolumn: 6 miesięcy i 556,02 zł na każdego rodzica.
    _rok_z_przychodem(conn, "90000.00")
    dzieci = (
        dataclasses.replace(_dziecko(id=1, miesiace=6), pesel=_PESEL_PIERWSZEGO),
        dataclasses.replace(
            _dziecko(id=2, miesiace=6, odlicza=pit36_ulgi.ODLICZA_MALZONEK), pesel=_PESEL_PIERWSZEGO
        ),
    )

    xml = _xml_z_ulgami(conn, _malzonek(), _ulgi(dzieci=dzieci))

    pe = etree.fromstring(xml).findall(f".//{NS_PIT_O}P_E")
    assert len(pe) == 1
    assert pe[0].findtext(f"{NS_PIT_O}P_E1") == _PESEL_PIERWSZEGO
    assert pe[0].findtext(f"{NS_PIT_O}P_E5") == "6"
    assert pe[0].findtext(f"{NS_PIT_O}P_E7") == "556.02"
    assert pe[0].findtext(f"{NS_PIT_O}P_E6") == "6"
    assert pe[0].findtext(f"{NS_PIT_O}P_E8") == "556.02"


def test_podatnik_i_malzonek_dziela_dziecko_w_jednym_wierszu_p_e(conn: sqlite3.Connection):
    # Jedno dziecko: 6 miesięcy u podatnika i 6 u małżonka, wspólne rozliczenie, dochód 90 000 zł (próg 112 000 zł).
    # 92,67 × 6 = 556,02 zł na każdego. Jeden wiersz P_E niesie obie pary kolumn: P_E5/P_E7 i P_E6/P_E8.
    _rok_z_przychodem(conn, "90000.00")
    dzieci = (
        _dziecko(id=1, miesiace=6),
        _dziecko(id=2, miesiace=6, odlicza=pit36_ulgi.ODLICZA_MALZONEK),
    )

    xml = _xml_z_ulgami(conn, _malzonek(), _ulgi(dzieci=dzieci))

    pe = etree.fromstring(xml).findall(f".//{NS_PIT_O}P_E")
    assert len(pe) == 1
    assert pe[0].findtext(f"{NS_PIT_O}P_E5") == "6"
    assert pe[0].findtext(f"{NS_PIT_O}P_E7") == "556.02"
    assert pe[0].findtext(f"{NS_PIT_O}P_E6") == "6"
    assert pe[0].findtext(f"{NS_PIT_O}P_E8") == "556.02"


def test_dwa_rozne_pesele_to_dwoje_dzieci_bez_progu():
    # Dwoje dzieci o tym samym imieniu, nazwisku i dacie, ale z różnym PESEL-em: to dwa dzieci po 12 miesięcy,
    # 2 224,08 zł, bez progu (art. 27f ust. 2 pkt 2). Nie wolno ich skleić w jedno.
    dzieci = (
        dataclasses.replace(_dziecko(id=1), pesel=_PESEL_PIERWSZEGO),
        dataclasses.replace(_dziecko(id=2), pesel=_PESEL_DRUGIEGO),
    )
    ulga = pit36_ulgi.ulga_na_dzieci(
        dzieci,
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("150000"),
        dochod_malzonka=Decimal("0"),
    )

    assert ulga.przysluguje_podatnik == Decimal("2224.08")


def test_dwa_rozne_pesele_w_bazie_to_dwa_dzieci(conn: sqlite3.Connection):
    # To samo imię, nazwisko i data urodzenia, ale dwa różne PESEL-e: w bazie to dwa dzieci, każde z własnym
    # wpisem i kolejnością. Program nie zgaduje literówki w PESEL-u i nie odmawia, tylko liczy dwoje dzieci.
    for pesel in (_PESEL_PIERWSZEGO, _PESEL_DRUGIEGO):
        pit36_ulgi.dodaj_dziecko(
            conn,
            ROK,
            imie="Jan",
            nazwisko="Testowy",
            data_urodzenia="2015-05-01",
            pesel=pesel,
            miesiace=12,
            odlicza=pit36_ulgi.ODLICZA_PODATNIK,
        )

    ulgi = pit36_ulgi.wczytaj(conn, ROK)
    ulga = pit36_ulgi.ulga_na_dzieci(
        ulgi.dzieci,
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("150000"),
        dochod_malzonka=Decimal("0"),
    )

    assert len(ulga.dzieci) == 2
    assert ulga.przysluguje_podatnik == Decimal("2224.08")


def test_wpis_bez_peselu_pasujacy_do_dwojga_dzieci_odmawia():
    # Wpis bez PESEL-u o tym samym imieniu, nazwisku i dacie co dwoje dzieci z różnymi PESEL-ami: nie wiadomo, którego dotyczy.
    dzieci = (
        dataclasses.replace(_dziecko(id=1, miesiace=6), pesel=_PESEL_PIERWSZEGO),
        dataclasses.replace(_dziecko(id=2, miesiace=6), pesel=_PESEL_DRUGIEGO),
        _dziecko(id=3, miesiace=6),
    )
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            dzieci,
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("50000"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_wpisy_sprzeczne"


def test_dziecko_urodzone_29_lutego_nie_wywraca_liczenia_miesiecy():
    # Urodzone 29.02.2008: 18. urodziny wypadają 1.03.2026, więc małoletnie są styczeń i luty, czyli 2 miesiące.
    # 92,67 × 2 = 185,34 zł. Wcześniej program przerywał się wyjątkiem ValueError.
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(data_urodzenia=date(2008, 2, 29), miesiace=2, ma_orzeczenie=True),),
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("50000"),
        dochod_malzonka=Decimal("0"),
    )

    assert ulga.przysluguje_podatnik == Decimal("185.34")


def test_pojedynczy_wpis_za_duzo_miesiecy_mowi_o_pelnoletnosci():
    # Urodzone 10.06.2008: 18 lat kończy 10.06.2026, więc 12 miesięcy to za dużo. Komunikat dotyczy pełnoletniości,
    # a nie wpisów, bo jest jeden wpis i nie ma czego usuwać.
    with pytest.raises(PodatkiError, match="art. 27f ust. 6") as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(data_urodzenia=date(2008, 6, 10)),),
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("50000"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_miesiace"


def test_dwoje_dzieci_bez_progu_dochodu_150000_daje_2224_08():
    # Dwoje dzieci po 12 miesięcy, 92,67 zł × 12 × 2 = 2 224,08 zł. Art. 27f ust. 2 pkt 2 nie ma progu,
    # więc 150 000 zł bez małżonka nie wyłącza ulgi (dziś byłoby 0).
    dzieci = (_dziecko(id=1, data_urodzenia=date(2015, 5, 1)), _dziecko(id=2, data_urodzenia=date(2017, 5, 1)))
    ulga = pit36_ulgi.ulga_na_dzieci(
        dzieci,
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("150000"),
        dochod_malzonka=Decimal("0"),
    )

    assert ulga.przysluguje_podatnik == Decimal("2224.08")


def test_dwoje_dzieci_we_wspolnym_rozliczeniu_200000_daje_2224_08_w_poz_302(conn: sqlite3.Connection):
    # Łącznie 200 000 zł (150 000 + 50 000): dwoje dzieci bez progu, 2 224,08 zł. Podatek wspólny
    # 2 × (0,12 × 100 000 − 3 600) = 16 800 zł, więc ulga mieści się w podatku.
    _rok_z_przychodem(conn, "150000.00")
    dzieci = (
        _dziecko(id=1, data_urodzenia=date(2015, 5, 1)),
        _dziecko(id=2, data_urodzenia=date(2017, 5, 1)),
    )

    xml = _xml_z_ulgami(conn, _malzonek(przychod="50000.00"), _ulgi(dzieci=dzieci))

    assert _pozycja(xml, "P_302") == "2224.08"
    assert _pit_o_pozycja(xml, "P_50") == "2224.08"


def test_troje_dzieci_bez_progu_daje_4224_12():
    # 92,67 × 12 × 2 + 166,67 × 12 = 2 224,08 + 2 000,04 = 4 224,12 zł (art. 27f ust. 2 pkt 3 lit. a i b).
    dzieci = tuple(
        _dziecko(id=i, data_urodzenia=date(2015 + i, 5, 1)) for i in range(3)
    )
    ulga = pit36_ulgi.ulga_na_dzieci(
        dzieci,
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("150000"),
        dochod_malzonka=Decimal("0"),
    )

    assert ulga.przysluguje_podatnik == Decimal("4224.12")


def test_skladki_malzonka_w_poz_209_211_i_291_podstawa_po_skladkach(conn: sqlite3.Connection):
    # Małżonek: przychód 80 000 zł, koszty 3 000 zł, składki 10 968 zł. Dochód przed składkami 77 000 zł,
    # po składkach 66 032 zł. Podstawa 60 000 + 66 032 = 126 032 zł. Podatek wspólny:
    # 2 × (0,12 × 63 016 − 3 600) = 7 923,84 zł, w XML 7 924 zł (poz. 306).
    _rok_z_przychodem(conn, "60000.00")

    xml = _xml(conn, _malzonek(przychod="80000.00", koszty="3000.00", skladki="10968.00"))

    # Przychód małżonka 80 000 zł w poz. 139 i 197 (ręcznie: 80000), koszty 3 000 zł w poz. 140 i 198.
    assert Decimal(_pozycja(xml, "P_139")) == Decimal("80000")
    assert Decimal(_pozycja(xml, "P_197")) == Decimal("80000")
    assert _pozycja(xml, "P_199") == "77000.00"
    assert _pozycja(xml, "P_209") == "10968.00"
    assert _pozycja(xml, "P_211") == "66032.00"
    assert _pozycja(xml, "P_291") == "66032.00"
    assert _pozycja(xml, "P_292") == "126032.00"
    assert _pozycja(xml, "P_306") == "7924"


def test_malzonek_bez_skladek_odmawia_zamiast_zgadywac(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "60000.00")

    with pytest.raises(PodatkiError, match="Brak składek") as blad:
        _xml(conn, _malzonek(przychod="80000.00", koszty="3000.00", skladki=None))
    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def test_skladki_malzonka_wieksze_od_dochodu_odmawiaja_jak_strata_malzonka(conn: sqlite3.Connection):
    # Przychód 10 000 zł i składki 10 968 zł: dochodu przed składkami nie wystarcza, to strata małżonka.
    _rok_z_przychodem(conn, "60000.00")

    with pytest.raises(PodatkiError, match="straty małżonka"):
        _xml(conn, _malzonek(przychod="10000.00", koszty="0", skladki="10968.00"))


def test_skladki_malzonka_pomniejszaja_dochod_do_progu_ulgi(conn: sqlite3.Connection):
    # Podatnik 50 000 zł, małżonek 70 000 zł przychodu, składki 10 000 zł: po składkach małżonek 60 000 zł,
    # razem 110 000 zł ≤ 112 000 zł, więc ulga 92,67 × 12 = 1 112,04 zł (art. 27f ust. 2a). Bez odjęcia składek byłoby 120 000 zł.
    _rok_z_przychodem(conn, "50000.00")

    xml = _xml_z_ulgami(
        conn,
        _malzonek(przychod="70000.00", koszty="0", skladki="10000.00"),
        _ulgi(dzieci=(_dziecko(),)),
    )

    assert _pozycja(xml, "P_302") == "1112.04"


def test_internet_tylko_w_roku_pierwszym_i_kolejnym_do_760_zl():
    def ulgi(pierwszy: int) -> pit36_ulgi.UlgiZeznania:
        return pit36_ulgi.UlgiZeznania(
            dzieci=(),
            ikze=(),
            darowizny=(),
            internet=pit36_ulgi.UlgaInternet(wydatki=Decimal("1000.00"), rok_pierwszego_odliczenia=pierwszy),
        )

    assert pit36_ulgi.ulga_internetowa(ulgi(2026), ROK) == Decimal("760")
    assert pit36_ulgi.ulga_internetowa(ulgi(2025), ROK) == Decimal("760")
    assert pit36_ulgi.ulga_internetowa(ulgi(2024), ROK) == Decimal("0")


def test_internet_2027_tylko_gdy_pierwsze_odliczenie_w_2026():
    # Ulga uchylona od 1.01.2027 (art. 4 ust. 1 ustawy z 22.10.2026, Dz.U. 2026 poz. 1541). Art. 5 ust. 1 zostawia
    # ją w zeznaniu za 2027 tylko temu, kto po raz pierwszy skorzystał w zeznaniu za 2026. Wydatki 1000,00 zł:
    # za 2027 przy pierwszym odliczeniu w 2026 r. to limit 760,00 zł, przy pierwszym w 2027 r. zero, a za 2028 r. zero.
    def ulgi(pierwszy: int) -> pit36_ulgi.UlgiZeznania:
        return pit36_ulgi.UlgiZeznania(
            dzieci=(),
            ikze=(),
            darowizny=(),
            internet=pit36_ulgi.UlgaInternet(wydatki=Decimal("1000.00"), rok_pierwszego_odliczenia=pierwszy),
        )

    assert pit36_ulgi.ulga_internetowa(ulgi(2026), 2027) == Decimal("760")
    assert pit36_ulgi.ulga_internetowa(ulgi(2027), 2027) == Decimal("0")
    assert pit36_ulgi.ulga_internetowa(ulgi(2026), 2028) == Decimal("0")


def test_internet_2027_z_pierwszym_odliczeniem_w_2027_odmawia_zapisu(conn):
    # Zapis za 2027 r. z rokiem pierwszego odliczenia 2027 jest odmową, nie zerem: program nie zgaduje.
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ustaw_internet(conn, 2027, wydatki=Decimal("1000.00"), rok_pierwszego_odliczenia=2027)
    assert blad.value.kod == "podatki.pit36_ulgi_dane"
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_internet").fetchone()[0] == 0
    pit36_ulgi.ustaw_internet(conn, 2027, wydatki=Decimal("1000.00"), rok_pierwszego_odliczenia=2026)
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_internet").fetchone()[0] == 1


def test_internet_poza_rokiem_pierwszego_odliczenia_i_nastepnym_odmawia(conn):
    """Ulgę internetową odlicza się w roku pierwszego odliczenia i w roku następnym, więc zapis za 2026 r.
    z pierwszym odliczeniem w 2024 r. nie ma czego wpisać: odmowa, zamiast wiersza, który potem cicho
    daje zero (`ulga_internetowa`).

    Ręcznie: 2026 nie należy do (2024, 2025), więc tabela zostaje pusta. Stary kod zapisuje wiersz,
    więc asercja `COUNT(*) == 0` pada na nim."""
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ustaw_internet(conn, 2026, wydatki=Decimal("760"), rok_pierwszego_odliczenia=2024)
    assert blad.value.kod == "podatki.pit36_ulgi_dane"
    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_internet").fetchone()[0] == 0


def test_wplaty_ikze_ponad_limit_2026_odmawiaja():
    # Limit 2026 z obwieszczenia MRPiPS (M.P. 2025 poz. 1156, pkt 2): 16 956 zł.
    ulgi = _ulgi(
        ikze=(
            pit36_ulgi.WplataIkze(id=1, data_wplaty=date(ROK, 3, 1), kwota=Decimal("16000.00")),
            pit36_ulgi.WplataIkze(id=2, data_wplaty=date(ROK, 9, 1), kwota=Decimal("957.00")),
        )
    )

    with pytest.raises(PodatkiError, match="16956 zł"):
        pit36_ulgi.ikze_do_odliczenia(ulgi, ROK)


def test_wplaty_ikze_2027_maja_limit_18059_40():
    # Limit 2027 z obwieszczenia MRPiPS (M.P. 2026 poz. 1062, pkt 2): 18 059,40 zł. Wpłata 17 500,00 zł mieści
    # się w limicie, a 18 059,41 zł przekracza go o grosz. Limit z 2026 (16 956 zł) odmówiłby obu.
    ulgi = _ulgi(ikze=(pit36_ulgi.WplataIkze(id=1, data_wplaty=date(2027, 3, 1), kwota=Decimal("17500.00")),))
    assert pit36_ulgi.ikze_do_odliczenia(ulgi, 2027) == Decimal("17500.00")

    ponad = _ulgi(ikze=(pit36_ulgi.WplataIkze(id=1, data_wplaty=date(2027, 3, 1), kwota=Decimal("18059.41")),))
    with pytest.raises(PodatkiError, match="18059.40 zł"):
        pit36_ulgi.ikze_do_odliczenia(ponad, 2027)


def test_wplaty_ikze_po_2027_bez_reguly_odmawiaja():
    # Okno limitu kończy się 31.12.2027: na 2028 program nie przenosi kwoty z 2027, tylko odmawia.
    ulgi = _ulgi(ikze=(pit36_ulgi.WplataIkze(id=1, data_wplaty=date(2028, 3, 1), kwota=Decimal("1000.00")),))
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ikze_do_odliczenia(ulgi, 2028)
    assert blad.value.kod == "podatki.brak_reguly"


def test_zeznanie_bez_pit_d_i_z_jednym_zalacznikiem_pit_b(conn: sqlite3.Connection):
    # PIT/D (ulga odsetkowa, wydatki mieszkaniowe) program nie obsługuje, a załącznik jest opcjonalny, więc
    # się nie dołącza. P_516 to liczba załączników PIT/B: jeden. Przed poprawką każde zeznanie miało PIT/D
    # z zerami, a P_516 brakowało. Dochód 50 000 zł: 0,12 × 50 000 − 3 600 = 2 400 zł (P_306).
    _rok_z_przychodem(conn, "50000.00")

    xml = _xml(conn, None)

    assert b"Zalacznik_PIT_D" not in xml
    assert _pozycja(xml, "P_516") == "1"
    assert _pozycja(xml, "P_306") == "2400"


def _brak_pozycji(xml: bytes, nazwa: str) -> None:
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}{nazwa}"), nazwa


def test_kwartalne_zaliczki_podatnika_daja_p_52(conn: sqlite3.Connection):
    # Art. 44 ust. 3g: podatnik wybrał kwartalny sposób. Przed poprawką zeznanie nie mówiło o tym nic.
    # Dochód 50 000 zł bez małżonka: P_52 = 1, a P_54 (uproszczony) nie występuje.
    _rok_z_przychodem(conn, "50000.00", zaliczki_sposob="kwartalne", wczesniejsza_dzialalnosc=False)
    # Pierwszy rok działalności bez wcześniejszej działalności: kwartalne przysługują bez progu małego podatnika (art. 44 ust. 3h).

    xml = _xml(conn, None, od_dzialalnosci=date(ROK, 1, 1))

    assert _pozycja(xml, "P_52") == "1"
    _brak_pozycji(xml, "P_54")


def test_uproszczone_zaliczki_podatnika_daja_p_54(conn: sqlite3.Connection):
    # Art. 44 ust. 6b: wpłacanie w formie uproszczonej to P_54, a P_52 wtedy nie występuje.
    _rok_z_przychodem(conn, "50000.00", zaliczki_sposob="uproszczone")
    # Działalność od 2020: uproszczone nie przysługują temu, kto zaczął w roku poprzednim albo w tym (art. 44 ust. 6e).
    # Podstawa to dochód z zeznania za poprzedni rok: 50 000 zł ponad próg 30 000 zł (art. 44 ust. 6b pkt 1).
    zaliczki_sposob.zapisz_podstawe(conn, rok=ROK, dochod_r1=Decimal("50000"), dochod_r2=None)

    xml = _xml(conn, None, od_dzialalnosci=date(2020, 1, 1))

    assert _pozycja(xml, "P_54") == "1"
    _brak_pozycji(xml, "P_52")


def test_wspolne_rozliczenie_kwartalny_malzonek_daje_p_53(conn: sqlite3.Connection):
    # Podatnik miesięcznie, małżonek kwartalnie (XSD: P_53 to „Małżonek wybrał kwartalny”). Dochód 200 000 zł,
    # małżonek bez dochodu: podatek wspólny 2 × (0,12 × 100 000 − 3 600) = 16 800 zł, a wybór idzie do P_53.
    _rok_z_przychodem(conn, "200000.00")

    xml = _xml(conn, _malzonek(sposob_zaliczek="kwartalne"))

    assert _pozycja(xml, "P_53") == "1"
    _brak_pozycji(xml, "P_52")
    _brak_pozycji(xml, "P_55")


def test_wspolne_rozliczenie_bez_sposobu_zaliczek_malzonka_odmawia(conn: sqlite3.Connection):
    # Program nie zgaduje sposobu zaliczek małżonka: bez wpisu P_53 albo P_55 nie ma, a domyślny miesięczny byłby zgadywaniem.
    _rok_z_przychodem(conn, "200000.00")

    with pytest.raises(PodatkiError, match="sposobu wpłacania zaliczek małżonka"):
        _xml(conn, _malzonek(sposob_zaliczek=None))


def _xml_osobno(
    conn: sqlite3.Connection,
    ulgi: pit36_ulgi.UlgiZeznania,
    osobno: pit36_xml.DochodMalzonkaOsobnoP36 | None,
    stan: str | None,
) -> bytes:
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(
        conn, ROK, zaliczki, malzonek=None, ulgi=ulgi, stan_cywilny=stan, malzonek_osobno=osobno
    )
    return pit36_xml.buduj_xml(obl, _podatnik(), None, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE)


def test_malzonek_rozliczajacy_sie_osobno_wlicza_sie_do_progu_112000(conn: sqlite3.Connection):
    # Małżeństwo przez cały rok, rozliczenie osobne. Podatnik 60 000 zł, małżonek 40 000 zł, bez składek:
    # łącznie 100 000 zł ≤ 112 000 zł (art. 27f ust. 2 pkt 1 lit. a), więc ulga 92,67 × 12 = 1 112,04 zł.
    # Przed poprawką program liczył próg 56 000 zł bez małżonka i wymagał pytania o samotność (lub odmawiał).
    _rok_z_przychodem(conn, "60000.00")
    osobno = pit36_xml.DochodMalzonkaOsobnoP36(dochod=Decimal("40000.00"), skladki_spoleczne=Decimal("0"))
    ulgi = _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_PODATNIK),))

    xml = _xml_osobno(conn, ulgi, osobno, pit36_xml.STAN_MALZENSTWO)

    assert _pit_o_pozycja(xml, "P_50") == "1112.04"
    assert _pozycja(xml, "P_6") == "1"


def test_skladki_malzonka_osobno_zmniejszaja_dochod_do_progu(conn: sqlite3.Connection):
    # Podatnik 50 000 zł, małżonek rozliczający się osobno 70 000 zł przed składkami i 10 000 zł składek:
    # po składkach 60 000 zł, łącznie 110 000 zł ≤ 112 000 zł, ulga 1 112,04 zł. Bez odjęcia składek
    # byłoby 120 000 zł i ulga wymagałaby orzeczenia albo by przepadła.
    _rok_z_przychodem(conn, "50000.00")
    osobno = pit36_xml.DochodMalzonkaOsobnoP36(dochod=Decimal("70000.00"), skladki_spoleczne=Decimal("10000.00"))
    ulgi = _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_PODATNIK),))

    xml = _xml_osobno(conn, ulgi, osobno, pit36_xml.STAN_MALZENSTWO)

    assert _pit_o_pozycja(xml, "P_50") == "1112.04"


def test_ulga_na_dziecko_bez_stanu_cywilnego_odmawia(conn: sqlite3.Connection):
    # Bez stanu cywilnego program nie wie, czy próg to 56 000 zł czy 112 000 zł, więc nie zgaduje.
    _rok_z_przychodem(conn, "50000.00")
    ulgi = _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_PODATNIK),))

    with pytest.raises(PodatkiError, match="stanu cywilnego") as blad:
        _xml_osobno(conn, ulgi, None, None)
    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def test_malzenstwo_bez_dochodu_malzonka_przy_dziecku_odmawia(conn: sqlite3.Connection):
    # Stan „w małżeństwie przez cały rok” bez wpisanego małżonka (ani wspólnego, ani osobnego rozliczenia)
    # nie ma dochodu do progu 112 000 zł, więc zeznanie odmawia zamiast liczyć próg z samym podatnikiem.
    _rok_z_przychodem(conn, "50000.00")
    ulgi = _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_PODATNIK),))

    with pytest.raises(PodatkiError, match="nie zna dochodu małżonka"):
        _xml_osobno(conn, ulgi, None, pit36_xml.STAN_MALZENSTWO)


def test_stan_inny_zostawia_prog_56000_i_pyta_o_samotnosc(conn: sqlite3.Connection):
    # Stan „inny” to próg 56 000 zł. Podatnik 60 000 zł przekracza go, więc bez flagi samotnego wychowywania
    # program odmawia (art. 6 ust. 4c), a nie przyznaje ulgi po progu 112 000 zł.
    _rok_z_przychodem(conn, "60000.00")
    ulgi = _ulgi(dzieci=(_dziecko(odlicza=pit36_ulgi.ODLICZA_PODATNIK),))

    with pytest.raises(PodatkiError) as blad:
        _xml_osobno(conn, ulgi, None, pit36_xml.STAN_INNY)
    assert blad.value.kod == "podatki.ulga_dziecko_brak_samotnosci"


def test_stan_cywilny_i_dane_malzonka_osobno_wracaja_z_baza(conn: sqlite3.Connection):
    adres = _podatnik().adres
    wspolnie = pit36_dane.DanePitZeznania(
        adres=adres,
        malzonek=_malzonek(przychod="1200.50", koszty="200.00", skladki="100.00", sposob_zaliczek="kwartalne"),
        stan_cywilny=pit36_xml.STAN_MALZENSTWO,
    )
    pit36_dane.zapisz(conn, ROK, wspolnie)
    pit36_dane.zapisz_rozliczenie(conn, ROK, stan_cywilny=wspolnie.stan_cywilny, malzonek_osobno=None)
    assert pit36_dane.wczytaj(conn, ROK) == wspolnie

    osobno = pit36_dane.DanePitZeznania(
        adres=adres,
        malzonek=None,
        stan_cywilny=pit36_xml.STAN_MALZENSTWO,
        malzonek_osobno=pit36_xml.DochodMalzonkaOsobnoP36(
            dochod=Decimal("100000.00"), skladki_spoleczne=Decimal("10968.00")
        ),
    )
    pit36_dane.zapisz(conn, ROK, osobno)
    pit36_dane.zapisz_rozliczenie(
        conn, ROK, stan_cywilny=osobno.stan_cywilny, malzonek_osobno=osobno.malzonek_osobno
    )
    assert pit36_dane.wczytaj(conn, ROK) == osobno


def test_napisy_z_nieznanym_stanem_cywilnym_odmawiaja(tmp_path, conn: sqlite3.Connection):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_podatki.zapisz_dane_pit36_z_napisow(
            _cfg(tmp_path),
            conn,
            ROK,
            kontekst=kontekst_testowy("zeznanie PIT-36 w teście"),
            wojewodztwo="mazowieckie",
            powiat="Testowy",
            gmina="Testowa",
            miejscowosc="Testowo",
            kod_pocztowy="00-001",
            nr_domu="1",
            stan_cywilny="rozwiedziony",
        )
    assert blad.value.kod == "podatki.pit36_stan_cywilny"


def test_nadplata_zaliczek_wraca_jako_p_435_bez_doplaty(conn: sqlite3.Connection):
    # Dochód 35 000 zł: podatek 600 zł. Zaliczka za marzec wpłacona 700 zł, więc wpłaty przewyższają podatek
    # o 700 − 600 = 100 zł: P_435 = 100, a P_433 nie występuje.
    _rok_z_przychodem(conn, "35000.00")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("700"),
    )

    xml = _xml(conn, None)

    assert Decimal(_pozycja(xml, "P_435")) == Decimal("100")
    _brak_pozycji(xml, "P_433")


def test_ulga_na_dzieci_wieksza_od_podatku_przy_wspolnym_rozliczeniu_odmawia(conn: sqlite3.Connection):
    # Dochód każdego małżonka 30 000 zł: podatek wspólny 2 × (0,12 × 30 000 − 3 600) = 0 zł. Ulga na jedno dziecko
    # przez 12 miesięcy to 1 112,04 zł, więc cała nadwyżka 1 112,04 zł byłaby dodatkowym zwrotem. Przy wspólnym
    # rozliczeniu limit liczy się z składek obojga, a składek małżonka program nie zna, więc odmawia.
    _rok_z_przychodem(conn, "30000.00")

    with pytest.raises(PodatkiError, match="przewyższa podatek") as blad:
        _xml_z_ulgami(conn, _malzonek(przychod="30000.00", koszty="0", skladki="0"), _ulgi(dzieci=(_dziecko(),)))

    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def test_ikze_i_internet_zmniejszaja_dochod_i_wchodza_do_pit_o_i_xml(conn: sqlite3.Connection):
    # Dochód 50 000 zł. Wpłata na IKZE 16 000 zł (limit 2026: 16 956 zł) i wydatki na internet 1 000 zł przy roku
    # pierwszego odliczenia 2026: ulga 760 zł (limit roku). Odliczenia od dochodu 16 000 + 760 = 16 760 zł, więc
    # dochód podatnika 50 000 − 16 760 = 33 240 zł. Podatek 0,12 × 33 240 − 3 600 = 388,80 zł, w XML 389 zł (P_306).
    # Bez IKZE i internetu byłoby 0,12 × 50 000 − 3 600 = 2 400 zł, więc pominięcie odliczeń przewróci test.
    _rok_z_przychodem(conn, "50000.00")
    ulgi = pit36_ulgi.UlgiZeznania(
        dzieci=(),
        ikze=(pit36_ulgi.WplataIkze(id=1, data_wplaty=date(ROK, 3, 1), kwota=Decimal("16000.00")),),
        darowizny=(),
        internet=pit36_ulgi.UlgaInternet(wydatki=Decimal("1000.00"), rok_pierwszego_odliczenia=ROK),
    )

    xml = _xml_z_ulgami(conn, None, ulgi)

    assert _pozycja(xml, "P_212") == "16760.00"
    assert _pozycja(xml, "P_290") == "33240.00"
    assert _pozycja(xml, "P_306") == "389"
    assert _pit_o_pozycja(xml, "P_27") == "760.00"
    assert _pit_o_pozycja(xml, "P_31") == "16000.00"
    assert _pit_o_pozycja(xml, "P_42") == "16760.00"


def _xml_z_rozliczeniem(
    conn: sqlite3.Connection,
    *,
    stan: str | None,
    malzonek_osobno: pit36_xml.DochodMalzonkaOsobnoP36 | None,
    ulgi: pit36_ulgi.UlgiZeznania,
) -> bytes:
    """XML bez wspolnego malzonka, ze stanem i dochodem malzonka osobno podanymi wprost, tak jak robi usluga."""
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(
        conn, ROK, zaliczki, malzonek=None, ulgi=ulgi, stan_cywilny=stan, malzonek_osobno=malzonek_osobno
    )
    return pit36_xml.buduj_xml(obl, _podatnik(), None, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE)


def _osobno(dochod: str) -> pit36_xml.DochodMalzonkaOsobnoP36:
    return pit36_xml.DochodMalzonkaOsobnoP36(dochod=Decimal(dochod), skladki_spoleczne=Decimal("0"))


def test_dziecko_bez_stanu_cywilnego_odmawia_i_nazywa_flage(conn: sqlite3.Connection):
    # Próg ulgi zależy od stanu cywilnego (art. 27f ust. 2 pkt 1), więc bez niego program nie liczy ulgi.
    _rok_z_przychodem(conn, "50000.00")
    with pytest.raises(PodatkiError, match="--stan-cywilny malzenstwo_caly_rok") as blad:
        _xml_z_rozliczeniem(conn, stan=None, malzonek_osobno=None, ulgi=_ulgi(dzieci=(_dziecko(),)))
    assert blad.value.kod == "podatki.zeznanie_nieobslugiwane"


def test_malzenstwo_bez_dochodu_malzonka_z_dzieckiem_odmawia(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "50000.00")
    with pytest.raises(PodatkiError, match="--malzonek-osobno-dochod"):
        _xml_z_rozliczeniem(
            conn, stan=pit36_xml.STAN_MALZENSTWO, malzonek_osobno=None, ulgi=_ulgi(dzieci=(_dziecko(),))
        )


def test_dochod_malzonka_osobno_wymaga_stanu_malzenstwa(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "50000.00")
    with pytest.raises(PodatkiError, match="malzenstwo_caly_rok"):
        _xml_z_rozliczeniem(conn, stan=pit36_xml.STAN_INNY, malzonek_osobno=_osobno("62000.00"), ulgi=_ulgi())


def test_malzonek_osobno_rowno_112000_zachowuje_ulge(conn: sqlite3.Connection):
    # 50 000 + 62 000 = 112 000 zł: próg jest włącznie (art. 27f ust. 2 pkt 1 lit. a, „nie przekroczyły”).
    # Podatek 50 000 × 12 % − 3 600 = 2 400 zł; ulga 1 112,04 zł; 2 400 − 1 112,04 = 1 287,96 zł → 1 288 zł.
    _rok_z_przychodem(conn, "50000.00")
    xml = _xml_z_rozliczeniem(
        conn,
        stan=pit36_xml.STAN_MALZENSTWO,
        malzonek_osobno=_osobno("62000.00"),
        ulgi=_ulgi(dzieci=(_dziecko(),)),
    )
    assert _pozycja(xml, "P_306") == "1288"
    assert _pit_o_pozycja(xml, "P_50") == "1112.04"


def test_malzonek_osobno_ponad_112000_nie_daje_ulgi(conn: sqlite3.Connection):
    # 50 000 + 62 000,01 = 112 000,01 zł: ponad próg, ulga przepada w całości. Dziecko z orzeczeniem nie ma
    # progu, więc tu `ma_orzeczenie=False` pokazuje, że program nie pyta, tylko nie daje ulgi. Podatek zostaje 2 400 zł.
    _rok_z_przychodem(conn, "50000.00")
    xml = _xml_z_rozliczeniem(
        conn,
        stan=pit36_xml.STAN_MALZENSTWO,
        malzonek_osobno=_osobno("62000.01"),
        ulgi=_ulgi(dzieci=(_dziecko(ma_orzeczenie=False),)),
    )
    assert _pozycja(xml, "P_306") == "2400"
    assert etree.fromstring(xml).find(f".//{NS_PIT_O}P_50") is None


def test_dziecko_odliczane_przez_malzonka_osobno_nie_wchodzi_do_ulgi_podatnika(conn: sqlite3.Connection):
    # Dwoje dzieci po 12 miesięcy, ulgę na drugie odlicza małżonek rozliczający się osobno. Ulga na dwoje dzieci nie ma
    # progu (art. 27f ust. 2 pkt 2), a przy rozliczeniu osobnym ulga małżonka jest w jego zeznaniu, nie w tym.
    # Podatek 50 000 × 12 % − 3 600 = 2 400 zł; ulga podatnika 92,67 × 12 = 1 112,04 zł; 2 400 − 1 112,04 = 1 287,96 → 1 288 zł.
    _rok_z_przychodem(conn, "50000.00")
    xml = _xml_z_rozliczeniem(
        conn,
        stan=pit36_xml.STAN_MALZENSTWO,
        malzonek_osobno=_osobno("62000.00"),
        ulgi=_ulgi(
            dzieci=(
                _dziecko(id=1, miesiace=12),
                _dziecko(id=2, data_urodzenia=date(2017, 3, 10), miesiace=12, odlicza=pit36_ulgi.ODLICZA_MALZONEK),
            )
        ),
    )
    assert _pozycja(xml, "P_306") == "1288"
    assert _pit_o_pozycja(xml, "P_50") == "1112.04"


def _xml_z_stanem(
    conn: sqlite3.Connection,
    *,
    stan: str | None,
    malzonek: pit36_xml.DaneMalzonkaP36 | None,
    malzonek_osobno: pit36_xml.DochodMalzonkaOsobnoP36 | None,
    ulgi: pit36_ulgi.UlgiZeznania,
) -> bytes:
    """XML ze stanem podanym wprost, z małżonkiem wspólnym albo bez, tak jak robi usługa."""
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(
        conn, ROK, zaliczki, malzonek=malzonek, ulgi=ulgi, stan_cywilny=stan, malzonek_osobno=malzonek_osobno
    )
    return pit36_xml.buduj_xml(obl, _podatnik(), malzonek, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE)


@pytest.mark.parametrize("dochod_malzonka_osobno", [None, "90000.00"])
def test_slub_w_trakcie_roku_daje_ulge_przy_rozliczeniu_osobnym(conn: sqlite3.Connection, dochod_malzonka_osobno):
    # Ślub 10 czerwca, jedno dziecko przez 12 miesięcy, dochód podatnika 55 000 zł: lit. b (56 000 zł) spełniony,
    # ulga 92,67 × 12 = 1 112,04 zł. Podatek 55 000 × 12 % − 3 600 = 3 000 zł, po uldze 3 000 − 1 112,04 = 1 887,96 → 1 888 zł.
    # Dochód małżonka (90 000 zł albo brak) do progu nie wchodzi: razem 145 000 zł przekroczyłoby lit. a.
    _rok_z_przychodem(conn, "55000.00")
    malzonek_osobno = None if dochod_malzonka_osobno is None else _osobno(dochod_malzonka_osobno)
    xml = _xml_z_stanem(
        conn,
        stan=pit36_xml.STAN_SLUB_W_TRAKCIE_ROKU,
        malzonek=None,
        malzonek_osobno=malzonek_osobno,
        ulgi=_ulgi(dzieci=(_dziecko(),)),
    )
    assert _pozycja(xml, "P_306") == "1888"
    assert _pit_o_pozycja(xml, "P_50") == "1112.04"


def test_slub_w_trakcie_roku_powyzej_56000_nie_daje_ulgi(conn: sqlite3.Connection):
    # Dochód podatnika 57 000 zł przekracza 56 000 zł (lit. b), dochód małżonka 90 000 zł do progu nie wchodzi.
    # Dziecko bez samotnego wychowywania i bez orzeczenia (`ma_orzeczenie=False`, bez progu z art. 27f ust. 2e).
    # Podatek 57 000 × 12 % − 3 600 = 3 240 zł, bez ulgi.
    _rok_z_przychodem(conn, "57000.00")
    xml = _xml_z_stanem(
        conn,
        stan=pit36_xml.STAN_SLUB_W_TRAKCIE_ROKU,
        malzonek=None,
        malzonek_osobno=_osobno("90000.00"),
        ulgi=_ulgi(dzieci=(_dziecko(samotnie_wychowuje=False, ma_orzeczenie=False),)),
    )
    assert _pozycja(xml, "P_306") == "3240"
    assert etree.fromstring(xml).find(f".//{NS_PIT_O}P_50") is None


def test_slub_w_trakcie_roku_wspolne_zeznanie_liczy_prog_tylko_z_dochodu_podatnika(conn: sqlite3.Connection):
    # Wspólne rozliczenie (art. 6 ust. 2 pkt 2) z małżonkiem 90 000 zł. Dochód podatnika 50 000 zł mieści się w 56 000 zł,
    # więc ulga 1 112,04 zł wchodzi. Podstawa wspólna (50 000 + 90 000) / 2 = 70 000 zł, podatek 2 × (0,12 × 70 000 −
    # 3 600) = 9 600 zł, po uldze 9 600 − 1 112,04 = 8 487,96 → 8 488 zł. Przy małżeństwie przez cały rok ta sama ulga
    # przepada, bo łącznie 140 000 zł > 112 000 zł: to pokazuje, że w ślubie małżonek do progu nie wchodzi.
    _rok_z_przychodem(conn, "50000.00")
    malzonek = _malzonek(przychod="90000.00", koszty="0", skladki="0")
    xml = _xml_z_stanem(
        conn,
        stan=pit36_xml.STAN_SLUB_W_TRAKCIE_ROKU,
        malzonek=malzonek,
        malzonek_osobno=None,
        ulgi=_ulgi(dzieci=(_dziecko(),)),
    )
    assert _pozycja(xml, "P_306") == "8488"
    assert _pit_o_pozycja(xml, "P_50") == "1112.04"

    # Przy małżeństwie przez cały rok łączne 140 000 zł > 112 000 zł, więc ulga przepada. Przy takim dochodzie program
    # pyta o orzeczenie (ust. 2e), bo bez niego nie wie, czy próg w ogóle obowiązuje; dlatego dziecko bez orzeczenia.
    xml_malzenstwo = _xml_z_stanem(
        conn,
        stan=pit36_xml.STAN_MALZENSTWO,
        malzonek=malzonek,
        malzonek_osobno=None,
        ulgi=_ulgi(dzieci=(_dziecko(ma_orzeczenie=False),)),
    )
    assert _pozycja(xml_malzenstwo, "P_306") == "9600"
    assert etree.fromstring(xml_malzenstwo).find(f".//{NS_PIT_O}P_50") is None


def test_slub_w_trakcie_roku_wspolne_bez_skladek_malzonka_odmawia(conn: sqlite3.Connection):
    # Wspólne zeznanie wymaga pełnych danych małżonka: bez składek nie ma dochodu do podstawy (poz. 209 i 211).
    _rok_z_przychodem(conn, "50000.00")
    with pytest.raises(PodatkiError, match="Brak składek na ubezpieczenia społeczne małżonka"):
        _xml_z_stanem(
            conn,
            stan=pit36_xml.STAN_SLUB_W_TRAKCIE_ROKU,
            malzonek=_malzonek(przychod="90000.00", koszty="0", skladki=None),
            malzonek_osobno=None,
            ulgi=_ulgi(),
        )


def test_malzonek_osobno_ponad_112000_bez_orzeczenia_pyta_zamiast_zgadywac(conn: sqlite3.Connection):
    _rok_z_przychodem(conn, "50000.00")
    with pytest.raises(PodatkiError, match="--ma-orzeczenie"):
        _xml_z_rozliczeniem(
            conn,
            stan=pit36_xml.STAN_MALZENSTWO,
            malzonek_osobno=_osobno("62000.01"),
            ulgi=_ulgi(dzieci=(_dziecko(),)),
        )


def test_pelnoletnie_uczace_sie_liczy_sie_obok_maloletniego():
    """Dwoje dzieci po 12 miesięcy: małoletnie urodzone 1.05.2015 (92,67 zł × 12 = 1 112,04 zł) i pełnoletnie
    urodzone 10.06.2008 z odpowiedzią „pkt 2” (art. 6 ust. 4c pkt 2 ustawy o PIT). Ulga na pełnoletnie dziecko liczy
    się tak samo (art. 27f ust. 6): 1 112,04 zł. Razem 2 × 1 112,04 = 2 224,08 zł. Dwoje dzieci nie ma progu dochodu
    (ust. 2 pkt 2), więc dochód 150 000 zł nie zeruje ulgi. Przed poprawką pełnoletnie dziecko odmawiało
    kodem podatki.ulga_dziecko_miesiace, a pole odpowiedzi nie istniało."""
    ulga = pit36_ulgi.ulga_na_dzieci(
        (
            _dziecko(id=1, data_urodzenia=date(2015, 5, 1)),
            _dziecko(id=2, data_urodzenia=date(2008, 6, 10), pelnoletnie_ust6=2),
        ),
        rok=ROK,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("150000.00"),
        dochod_malzonka=Decimal("0"),
    )
    assert ulga.przysluguje_podatnik == Decimal("2224.08")


def test_pelnoletnie_dziecko_podzial_6_i_6_miesiecy_przechodzi():
    """Pełnoletnie dziecko urodzone 10.06.2008, odpowiedź „pkt 2”, po 6 miesięcy u podatnika i u małżonka.
    Dwa wpisy tego samego dziecka to jedno dziecko. Dochód rodziców 30 000 zł + 30 000 zł = 60 000 zł, poniżej
    progu 112 000 zł przy małżeństwie przez cały rok. Każdy z rodziców odlicza 92,67 zł × 6 = 556,02 zł."""
    ulga = pit36_ulgi.ulga_na_dzieci(
        (
            _dziecko(
                id=1, data_urodzenia=date(2008, 6, 10), miesiace=6,
                odlicza=pit36_ulgi.ODLICZA_PODATNIK, pelnoletnie_ust6=2,
            ),
            _dziecko(
                id=2, data_urodzenia=date(2008, 6, 10), miesiace=6,
                odlicza=pit36_ulgi.ODLICZA_MALZONEK, pelnoletnie_ust6=2,
            ),
        ),
        rok=ROK,
        malzonek_wpisany=True,
        dochod_podatnika=Decimal("30000.00"),
        dochod_malzonka=Decimal("30000.00"),
    )
    assert ulga.przysluguje_podatnik == Decimal("556.02")
    assert ulga.przysluguje_malzonek == Decimal("556.02")


def test_pelnoletnie_do_25_lat_miesiace_po_ukonczeniu_25_lat_odpadaja():
    """Dziecko urodzone 15.07.2001 z odpowiedzią „pkt 3” (art. 6 ust. 4c pkt 3: do 25. roku życia). Lata kończy
    15.07.2026. Miesiąc liczy się, gdy 1. dnia miesiąca dziecko nie ma jeszcze 25 lat, czyli styczeń–lipiec: 7 miesięcy
    (1.07.2026 dziecko ma 24 lata). Za 12 miesięcy odmowa, za 7: 92,67 zł × 7 = 648,69 zł."""
    dochod = {"dochod_podatnika": Decimal("50000.00"), "dochod_malzonka": Decimal("0")}
    with pytest.raises(PodatkiError, match="7 miesiącach") as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(data_urodzenia=date(2001, 7, 15), miesiace=12, pelnoletnie_ust6=3),),
            rok=ROK, malzonek_wpisany=False, **dochod,
        )
    assert blad.value.kod == "podatki.ulga_dziecko_miesiace"

    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(data_urodzenia=date(2001, 7, 15), miesiace=7, pelnoletnie_ust6=3),),
        rok=ROK, malzonek_wpisany=False, **dochod,
    )
    assert ulga.przysluguje_podatnik == Decimal("648.69")


def test_sprzeczne_odpowiedzi_pelnoletnie_w_grupie_odmawiaja():
    """Dwa wpisy tego samego pełnoletniego dziecka (po 6 miesięcy) z odpowiedziami „pkt 2” i „pkt 3”. Program nie
    wybiera jednej, tylko odmawia kodem podatki.ulga_dziecko_wpisy_sprzeczne."""
    dzieci = (
        _dziecko(id=1, data_urodzenia=date(2008, 6, 10), miesiace=6,
                 odlicza=pit36_ulgi.ODLICZA_PODATNIK, pelnoletnie_ust6=2),
        _dziecko(id=2, data_urodzenia=date(2008, 6, 10), miesiace=6,
                 odlicza=pit36_ulgi.ODLICZA_MALZONEK, pelnoletnie_ust6=3),
    )
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            dzieci, rok=ROK, malzonek_wpisany=True,
            dochod_podatnika=Decimal("30000.00"), dochod_malzonka=Decimal("30000.00"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_wpisy_sprzeczne"


def test_prog_zerujacy_ulge_dodaje_uwage_o_pelnoletnim_uczacym_sie():
    """Jedno dziecko małoletnie (ur. 1.05.2015), 12 miesięcy, bez małżonka, dochód 60 000,00 zł, podatnik nie wychowuje
    samotnie (`False`). Próg 56 000 zł jest przekroczony, więc ulga na jedno dziecko przepada: zamiast 92,67 zł × 12 =
    1 112,04 zł wychodzi 0,00 zł. Wynik niesie uwagę o pełnoletnim dziecku (art. 27f ust. 6). Dziecko ma odpowiedź
    „nie” o orzeczenie: bez niej program przy dochodzie ponad próg odmawia (test niżej), a nie zgaduje.
    Przed poprawką `UlgaNaDzieci` nie miał pola `uwaga`, więc asercja na atrybucie padała na AttributeError."""
    ulga = pit36_ulgi.ulga_na_dzieci(
        (_dziecko(samotnie_wychowuje=False, ma_orzeczenie=False),),
        rok=2026,
        malzonek_wpisany=False,
        dochod_podatnika=Decimal("60000.00"),
        dochod_malzonka=Decimal("0"),
    )
    assert ulga.przysluguje_podatnik == Decimal("0")
    assert "art. 27f ust. 6" in ulga.uwaga


def test_prog_bez_orzeczenia_nad_progiem_odmawia():
    """Ta sama sytuacja bez odpowiedzi o orzeczenie (art. 27f ust. 2e w związku z art. 26 ust. 7d): dochód 60 000 zł
    ponad próg 56 000 zł. Program nie zgaduje, czy próg obowiązuje, więc odmawia kodem
    `podatki.ulga_dziecko_brak_orzeczenia`, a nie zwraca uwagi."""
    with pytest.raises(PodatkiError) as blad:
        pit36_ulgi.ulga_na_dzieci(
            (_dziecko(samotnie_wychowuje=False),),
            rok=2026,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("60000.00"),
            dochod_malzonka=Decimal("0"),
        )
    assert blad.value.kod == "podatki.ulga_dziecko_brak_orzeczenia"


def test_wydruk_zeznania_pokazuje_uwagi_ulgi():
    """Wydruk kontrolny PIT-36 wypisuje uwagi z ulgi na dzieci (ustalenie: pole `uwagi` na zeznaniu). Kwoty wejściowe
    są dowolne, bo test sprawdza tylko, że tekst uwagi trafia na wydruk. Przed poprawką `ZeznaniePit36Xml` nie miał
    pola `uwagi`, więc konstruktor rzucał TypeError."""
    from pathlib import Path

    from eliczydlo.uslugi import podatki as uslugi_podatki

    wynik = uslugi_podatki.ZeznaniePit36Xml(
        rok=2026,
        sciezka=Path("2026-pit36.xml"),
        sposob_rozliczenia=1,
        podatek_nalezny=Decimal("9000"),
        podatek_do_zaplaty=Decimal("9000"),
        nadplata=Decimal("0"),
        dodatkowy_zwrot=Decimal("0"),
        zalacznik_pit_o=False,
        sha256="0" * 64,
        uwagi=("Próg dochodu zeruje ulgę na jedno dziecko.",),
    )
    assert "Próg dochodu zeruje ulgę na jedno dziecko." in uslugi_podatki.wydruk_zeznania_pit36(wynik)


def test_pelnoletnie_z_tekstu_przyjmuje_trzy_odpowiedzi_i_brak():
    """`nie` daje 0, `pkt2` daje 2, `pkt3` daje 3 (zbiór z CHECK w migracji 0508). Pusty tekst to brak odpowiedzi
    (`None`), a nie „nie”. Odpowiedź spoza zbioru to odmowa. Przed poprawką funkcji nie było."""
    assert pit36_ulgi.pelnoletnie_z_tekstu("nie") == 0
    assert pit36_ulgi.pelnoletnie_z_tekstu("pkt2") == 2
    assert pit36_ulgi.pelnoletnie_z_tekstu("pkt3") == 3
    assert pit36_ulgi.pelnoletnie_z_tekstu("  ") is None
    with pytest.raises(PodatkiError, match="nie, pkt2 albo pkt3"):
        pit36_ulgi.pelnoletnie_z_tekstu("tak")


def test_dziecko_z_odpowiedzia_pkt3_wraca_z_wczytaj(conn):
    """Dziecko urodzone 15.07.2001, 7 miesięcy ulgi (styczeń–lipiec 2026, przed 25. urodzinami w lipcu), odpowiedź
    `pkt3` zapisana jako 3. `wczytaj` ma zwrócić tę samą wartość. Przed poprawką kolumny nie było."""
    pit36_ulgi.dodaj_dziecko(
        conn,
        2026,
        imie="Anna",
        nazwisko="Testowa",
        data_urodzenia="2001-07-15",
        pesel=None,
        miesiace=7,
        odlicza="podatnik",
        pelnoletnie_ust6=3,
    )
    (dziecko,) = pit36_ulgi.wczytaj(conn, 2026).dzieci
    assert dziecko.pelnoletnie_ust6 == 3


def test_migracja_odrzuca_odpowiedz_spoza_zbioru(conn):
    """Kolumna `pelnoletnie_ust6` (migracja 0508) przyjmuje tylko 0, 2, 3 albo NULL. Wartość 1 to błąd bazy.
    Przed migracją kolumny nie było, więc UPDATE padał na braku kolumny."""
    conn.execute(
        "INSERT INTO zeznanie_pit36_dziecko (rok, imie, nazwisko, data_urodzenia, miesiace, odlicza) "
        "VALUES (2026, 'Jan', 'Testowy', '2008-06-10', 6, 'podatnik')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE zeznanie_pit36_dziecko SET pelnoletnie_ust6 = 1")


def test_xml_pit36_skala_zaliczka_za_marzec_po_koncu_lutego_wchodzi_do_naleznych(conn: sqlite3.Connection):
    """PIT-36 na skali, zaliczki kwartalne, działalność kończy się 28.02.2026, więc marzec to miesiąc 3 kwartału po
    końcu (art. 44 ust. 3g i 3h ustawy o PIT). Przychód stycznia 50 000 zł, bez kosztów i składek.
    Ręcznie: podatek roczny 12 % × 50 000 zł − 3 600 zł = 2 400 zł. Zaliczka za marzec 2 400 zł, wpłacona 20.04.2026
    (okres 2026-03). Oczekiwane w XML: P_307 (należne) = 2 400 zł, P_308 (do zapłaty ponad należne) = 0 zł,
    P_433 (dopłata) = 0 zł; P_309 i P_435 nie występują. Przed poprawką P_307 = 0 zł, a P_308 = 2 400 zł do zapłaty,
    choć zaliczka za ten sam miesiąc już była wpłacona."""
    _profil_skala(conn, "kwartalne", False)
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
        kwota_netto=Decimal("50000"),
        nip_pracodawcow=[],
    )
    for m in (1, 2):
        zamkniecie.zamknij_miesiac(conn, f"{ROK}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=ROK,
        data_spisu=date(ROK, 2, 28),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(ROK, 2, 28)}),
        ze_spisu_zakonczenia=True,
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(ROK, 4, 20),
        okres=f"{ROK}-03",
        kwota=Decimal("2400"),
    )

    koniec = date(ROK, 2, 28)
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK, od_dzialalnosci=date(ROK, 1, 1), data_zakonczenia=koniec)
    obl = pit36_xml.wylicz(
        conn, ROK, zaliczki, malzonek=None, ulgi=_BEZ_ULG, od_dzialalnosci=date(ROK, 1, 1), data_zakonczenia=koniec
    )
    xml = pit36_xml.buduj_xml(obl, _podatnik(), None, rok=ROK, katalog_xsd=SCHEMATY_XSD_DOMYSLNE)

    assert Decimal(_pozycja(xml, "P_307")) == Decimal("2400")
    assert Decimal(_pozycja(xml, "P_308")) == Decimal("0")
    assert Decimal(_pozycja(xml, "P_433")) == Decimal("0")
    _brak_pozycji(xml, "P_309")
    _brak_pozycji(xml, "P_435")
