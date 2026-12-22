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
from eliczydlo.podatki import pit36_dane, pit36_ulgi, pit36_xml, pit36l_xml, profil as podatki_profil
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow

NIP_PODATNIKA = "1122003017"
NIP_MALZONKA = "5260250274"
NS_PIT36 = "{http://crd.gov.pl/wzor/2026/10/13/14405/}"
NS_PIT_O = "{http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO3X/}"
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
        identyfikator=NIP_MALZONKA,
        rodzaj_identyfikatora="nip",
        imie="Anna",
        nazwisko="Testowa",
        data_urodzenia=date(1982, 3, 4),
        przychod=Decimal(przychod),
        koszty=Decimal(koszty),
        zaliczka_pobrana=Decimal("0"),
    )


_BEZ_ULG = pit36_ulgi.UlgiZeznania(dzieci=(), ikze=(), darowizny=(), internet=None)


def _xml(conn: sqlite3.Connection, malzonek: pit36_xml.DaneMalzonkaP36 | None) -> bytes:
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(conn, ROK, zaliczki, malzonek=malzonek, ulgi=_BEZ_ULG)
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
) -> pit36_ulgi.Dziecko:
    return pit36_ulgi.Dziecko(
        id=id,
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=data_urodzenia,
        pesel=None,
        miesiace=miesiace,
        odlicza=odlicza,
    )


def _xml_z_ulgami(
    conn: sqlite3.Connection,
    malzonek: pit36_xml.DaneMalzonkaP36 | None,
    ulgi: pit36_ulgi.UlgiZeznania,
) -> bytes:
    zaliczki = pit36l_xml.zaliczki_miesieczne(conn, ROK)
    obl = pit36_xml.wylicz(conn, ROK, zaliczki, malzonek=malzonek, ulgi=ulgi)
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


def test_ulga_na_dzieci_powyzej_progu_56000_nie_jest_wpisywana(conn: sqlite3.Connection):
    # Dochód 60 000 zł przekracza 56 000 zł przy braku małżonka: ulgi nie ma, więc nie ma PIT/O.
    _rok_z_przychodem(conn, "60000.00")

    xml = _xml_z_ulgami(conn, None, _ulgi(dzieci=(_dziecko(),)))

    assert not etree.fromstring(xml).findall(f".//{NS_PIT_O}Zalacznik_PIT_O")
    assert not etree.fromstring(xml).findall(f".//{NS_PIT36}P_302")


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


def test_to_samo_dziecko_drugi_raz_odmawia_i_wskazuje_wpis(conn: sqlite3.Connection):
    # Dziecko wpisane dwa razy (6 miesięcy, potem 12) liczy się jako dwoje: P_48 = 2, ulga
    # 1 668,06 zł zamiast 1 112,04 zł. Drugi wpis ma odmówić i podać numer pierwszego, a w bazie zostaje jeden wiersz.
    dodaj = dict(imie="Jan", nazwisko="Testowy", data_urodzenia="2015-05-01", pesel="15050112345")
    pit36_ulgi.dodaj_dziecko(conn, ROK, miesiace=6, odlicza=pit36_ulgi.ODLICZA_PODATNIK, **dodaj)
    numer = conn.execute("SELECT id FROM zeznanie_pit36_dziecko").fetchone()[0]

    with pytest.raises(PodatkiError, match=f"wpis nr {numer}"):
        pit36_ulgi.dodaj_dziecko(conn, ROK, miesiace=12, odlicza=pit36_ulgi.ODLICZA_PODATNIK, **dodaj)

    assert conn.execute("SELECT COUNT(*) FROM zeznanie_pit36_dziecko").fetchone()[0] == 1


def test_powtorka_dziecka_z_bazy_odmawia_przy_zeznaniu_z_numerami_wpisow(conn: sqlite3.Connection):
    # Po migracji 0275 powtórka, która różni się miesiącami, zostaje w bazie. P_48 liczy wiersze, więc
    # zeznanie ma odmówić i podać numery obu wpisów oraz polecenie usunięcia, a nie policzy dwojga.
    for miesiace in (6, 12):
        conn.execute(
            "INSERT INTO zeznanie_pit36_dziecko (rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza) "
            "VALUES (?, 'Jan', 'Testowy', '2015-05-01', NULL, ?, 'podatnik')",
            (ROK, miesiace),
        )
    dzieci = pit36_ulgi.wczytaj(conn, ROK).dzieci

    with pytest.raises(PodatkiError, match="dwa razy") as blad:
        pit36_ulgi.ulga_na_dzieci(
            dzieci,
            rok=ROK,
            malzonek_wpisany=False,
            dochod_podatnika=Decimal("49000"),
            dochod_malzonka=Decimal("0"),
        )

    assert "wpisy nr 1 i nr 2" in str(blad.value)
    assert "--id 2" in str(blad.value)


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
        (_dziecko(),),
        rok=ROK,
        malzonek_wpisany=True,
        dochod_podatnika=Decimal("100000.01"),
        dochod_malzonka=Decimal("12000"),
    )

    assert ulga.przysluguje_podatnik == Decimal("0")
    assert ulga.dzieci == ()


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
