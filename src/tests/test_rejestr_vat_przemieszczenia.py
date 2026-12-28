"""Przemieszczenie własnych towarów bez faktury i magazyn call-off wysłany z Polski
(art. 11 ust. 1, art. 13 ust. 3 i 4, art. 13h–13l, art. 29a ust. 3, art. 109 ust. 9–11c,
art. 113 ust. 1a ustawy o VAT).

Liczby policzone RĘCZNIE, nie funkcją programu:
- WDT 15.03.2027, cena nabycia 20 000,00 zł, stawka 0 %: K_21 = 20 000,00 zł, VAT 0 zł.
  W VAT-UE grupa 1: 20 000 zł (pełne złote, bez groszy).
- WNT 10 000,00 zł × 23 % = 2 300,00 zł: K_23 = 10 000,00, K_24 = 2 300,00; przy pełnym
  prawie do odliczenia K_42 = 10 000,00, K_43 = 2 300,00. Bez prawa: K_42 i K_43 puste.
- Naprawa: przemieszczenie do naprawy z art. 13 ust. 4 pkt 6 bez WDT, VAT 0 zł, bez VAT-UE.
- Call-off: wprowadzenie 10.01.2027, termin przejęcia 10.01.2028 (12 miesięcy; dzień
  startu nie wlicza się, koniec terminu to dzień o tym samym numerze), WDT z art. 13 ust. 3
  dnia 11.01.2028 (dzień następny po upływie terminu, art. 13l ust. 1). Wysyłka 10.01.2027
  trafia do ewidencji art. 109 ust. 11c i do VAT-UE grupy 4 za styczeń 2027.
- Limit zwolnienia (art. 113 ust. 1a): przemieszczenie WDT wlicza się od 1.01.2027, za 2026
  nie.

Testy jadą przez `uslugi.rejestr_vat` (kontekst i zapis w jednej transakcji), JPK przez
`jpk.dane.zbierz`, VAT-UE przez `vat_ue.dane.zbierz` i `uslugi.vat_ue.generuj` (walidacja XSD),
skrzynkę przez `uslugi.skrzynka._pozycje_call_off`, CLI przez `main(argv)`."""

from __future__ import annotations

from datetime import date, datetime
import csv
from decimal import Decimal

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import eksport as rv_eksport
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import maly_podatnik as uslugi_maly
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import os_podatkow as uslugi_os_podatkow
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.vat_ue import dane as vat_dane
from eliczydlo.vat_ue import xml as vat_xml
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, REPO_ROOT, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_jpk_v7m import _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd"
_TNS_VAT_UE = vat_xml.TNS_VAT_UE
_WYTWORZONO = datetime(2027, 2, 5, 8, 0, 0)


def _baza_z_profilem_vat(tmp_path, status_vat: str, czestotliwosc_jpk: str = "miesieczna"):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn, status_vat=status_vat, czestotliwosc_jpk=czestotliwosc_jpk)
    return cfg, conn


@pytest.fixture
def cfg_i_baza(tmp_path):
    cfg, conn = _baza_z_profilem_vat(tmp_path, "czynny")
    yield cfg, conn
    conn.close()


@pytest.fixture
def cfg_i_baza_kwartalny(tmp_path):
    """Kwartalnik od 1.01.2026: jeden profil od początku, bo drugi, nakładający się, odmawia zapisu (trigger 0026)."""
    cfg, conn = _baza_z_profilem_vat(tmp_path, "czynny", czestotliwosc_jpk="kwartalna")
    yield cfg, conn
    conn.close()


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _profil_vat_w_repo(repo) -> None:
    """Testy CLI zaczynają od katalogu bez bazy, więc profil VAT (czynny) zasiewam przed wywołaniem `main`."""
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_profil_vat(conn)
    conn.close()


def _kontekst():
    return kontekst_testowy()


def _wdt(cfg, conn, *, data: str = "2027-03-15", wartosc: str = "20000,00", nr: str = "DE123456789"):
    return uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), rodzaj="wdt", data=data, kraj="DE", nr_vat_ue=nr, wartosc=wartosc
    )


def _wysylka(cfg, conn, **kwargs):
    domyslne = {
        "nazwa_nabywcy": "Muster GmbH",
        "nr_vat_nabywcy": "DE987654321",
        "nr_vat_wlasny": "DE123456789",
        "data_wysylki": "2027-01-10",
        "data_wprowadzenia": "2027-01-10",
        "wartosc": "15000,00",
        "adres_magazynu": "Lagerstrasse 1, 10115 Berlin",
        "opis": "pompy hydrauliczne",
        "ilosc": "120 sztuk",
    }
    id_wysylki, _uwaga = uslugi_rejestr_vat.zapisz_call_off(cfg, conn, kontekst=_kontekst(), **(domyslne | kwargs))
    return id_wysylki


def _liczba(conn, tabela: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def _dowod(conn, numer: str = "WEW/2027/0001", data: str = "2027-05-10") -> None:
    """Dowód wywozu przez usługę (ta sama funkcja co CLI, okno i strona). Przy WDT z kwietnia 2027 termin wynosi 25.05.2027."""
    uslugi_rejestr_vat.zapisz_dowod_przemieszczenia(
        conn, kontekst=_kontekst(), numer=numer, data_otrzymania=data, dokument="CMR 2027/0001"
    )


def _dowod_w_dniu_przemieszczenia_dla_wdt(conn) -> None:
    """Dowód wywozu w dniu przemieszczenia dla każdego WDT bez dowodu, także z call-off. Dzień przemieszczenia leży
    przed terminem deklaracji swojego okresu, więc dowód daje 0 %. Testy sprawdzające K_21 i VAT-UE tych WDT wołają to
    przed asercją; regułę braku dowodu sprawdzają osobne testy."""
    brak = conn.execute(
        "SELECT dowod_sprzedazy, data_przemieszczenia FROM rejestr_vat_przemieszczenie WHERE rodzaj = 'wdt' "
        "AND id NOT IN (SELECT przemieszczenie_id FROM dowod_wywozu_przemieszczenia) ORDER BY id"
    ).fetchall()
    for numer, dzien in brak:
        _dowod(conn, numer, dzien)


@pytest.fixture(autouse=True)
def _dzis_2028(monkeypatch):
    """Terminy w testach wypadają w 2028 r., a rozliczenie z datą późniejszą niż dziś jest odmową.
    Dzisiaj ustawiam na 1.06.2028, żeby wynik nie zależał od zegara maszyny. Test przyszłej daty nadpisuje to."""
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2028, 6, 1))


# --- WDT z art. 13 ust. 3 -----------------------------------------------------------


def test_wdt_20000_zl_idzie_do_k21_w_jpk_i_do_vat_ue_grupa1(cfg_i_baza):
    cfg, conn = cfg_i_baza

    wynik = _wdt(cfg, conn)

    assert wynik.dowod == "WEW/2027/0001"
    assert wynik.podstawa == "art. 13 ust. 3"
    assert wynik.podatek == Decimal("0")
    assert wynik.kwoty == {"k_21": Decimal("20000.00")}
    # Bez faktury obowiązek przypada 15. dnia następnego miesiąca (art. 20 ust. 1): WDT z 15.03 wpada w kwiecień.
    # Bez dowodu wywozu WDT nie wykazuje się jako 0 % (art. 42 ust. 1 pkt 2 ustawy o VAT): JPK za kwiecień powstaje bez niej.
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("0")
    # Dowód w terminie (25.05.2027) daje 0 % w K_21; bez niego WDT nie wchodzi do kwietnia (art. 42 ust. 12 i 14).
    _dowod(conn, wynik.dowod, "2027-05-10")
    jpk = dane.zbierz(conn, "2027-04")
    assert jpk.k_21 == Decimal("20000.00")
    assert [(w.dowod_sprzedazy, w.typ_dokumentu, dict(w.kwoty)) for w in jpk.sprzedaz] == [
        ("WEW/2027/0001", "WEW", {"k_21": Decimal("20000.00")})
    ]
    assert vat_dane.zbierz(conn, "2027-04").pozycje == {("WDT", "DE", "123456789", 1): 20000}
    assert dane.zbierz(conn, "2027-03").k_21 == Decimal("0")


def test_wdt_jest_w_xml_vat_ue_i_przechodzi_xsd(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    # WDT z 15.03.2027 ma obowiązek 15.04.2027 (art. 20 ust. 1), więc trafia do VAT-UE za kwiecień, ale tylko z dowodem
    # wywozu w terminie (25.05.2027): bez dowodu informacja go pomija (ta sama reguła co dla WDT z faktury).
    _dowod(conn, "WEW/2027/0001", "2027-05-10")
    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-04", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)

    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Dc>20000</P_Dc>" in xml
    assert b"<P_Db>123456789</P_Db>" in xml


def test_wdt_z_przemieszczenia_bez_dowodu_wypada_z_vat_ue_i_wraca_z_dowodem(cfg_i_baza):
    """Informacja VAT-UE liczy WDT z przemieszczenia tak jak WDT z faktury: bez dowodu wywozu w terminie pozycja
    wypada i jest w wykluczeniach z podaniem, co wpisać; dowód w terminie ją przywraca z kwotą 20 000 zł."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)

    stan = vat_dane.zbierz(conn, "2027-04")
    assert stan.pozycje == {}
    assert len(stan.wykluczone) == 1
    assert "WEW/2027/0001" in stan.wykluczone[0]
    assert "rejestr-vat przemieszczenie-dowod" in stan.wykluczone[0]
    assert stan.ostrzezenia == stan.wykluczone

    _dowod(conn, "WEW/2027/0001", "2027-05-10")
    stan = vat_dane.zbierz(conn, "2027-04")
    assert stan.pozycje == {("WDT", "DE", "123456789", 1): 20000}
    assert stan.wykluczone == ()


def test_wdt_wlicza_sie_do_limitu_zwolnienia_od_2027_nie_za_2026(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2026-06-10", wartosc="1000,00")
    _wdt(cfg, conn, data="2027-03-15", wartosc="20000,00")

    # Rok 2026: przemieszczenie nie wchodzi do wartości sprzedaży (art. 113 ust. 1a dopiero od 2027).
    assert uslugi_zwolnienie_vat._wiersze_roku(conn, 2026) == ()
    wiersze = uslugi_zwolnienie_vat._wiersze_roku(conn, 2027)
    assert [(w.numer, w.dzien, w.netto) for w in wiersze] == [
        ("WEW/2027/0001", date(2027, 3, 15), Decimal("20000.00"))
    ]


def test_wdt_z_grudnia_liczy_sie_w_roku_dokonania_nie_w_okresie_jpk(cfg_i_baza):
    cfg, conn = cfg_i_baza
    # WDT z 20.12.2026 ma okres JPK 2027-01 (obowiązek 15.01.2027), ale czynność wykonano w 2026 r.:
    # limit art. 113 ust. 1a zaczyna się od 2027, więc 50 000 zł nie wchodzi do limitu 2027.
    _wdt(cfg, conn, data="2026-12-20", wartosc="50000,00")
    # WDT z 10.12.2027 ma okres 2028-01, ale wchodzi do limitu 2027 z dniem przemieszczenia.
    _wdt(cfg, conn, data="2027-12-10", wartosc="30000,00")

    assert uslugi_zwolnienie_vat._wiersze_roku(conn, 2026) == ()
    assert [(w.dzien, w.netto) for w in uslugi_zwolnienie_vat._wiersze_roku(conn, 2027)] == [
        (date(2027, 12, 10), Decimal("30000.00"))
    ]
    assert uslugi_zwolnienie_vat._wiersze_roku(conn, 2028) == ()


def test_skrzynka_czyta_lancuchy_wdt_raz_dla_calej_historii_vat_ue(cfg_i_baza, monkeypatch):
    """Skrzynka sprawdza VAT-UE za każdy miesiąc historii, ale łańcuchy WDT czyta raz: zerowe członki liczy przed pętlą
    miesięcy, a obecność informacji nie czyta uwag o wywozie. Trzy WDT z dowodem w terminie dają trzy pozycje.

    Ręcznie: WDT z 15.08, 15.09 i 15.10.2026 obowiązują w 2026-09, 2026-10 i 2026-11, czyli trzy pozycje za miesiące przed grudniem."""
    cfg, conn = cfg_i_baza
    for dzien in ("2026-08-15", "2026-09-15", "2026-10-15"):
        _wdt(cfg, conn, data=dzien)
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    wywolania: list[int] = []
    oryginalne = rv_nabycie._lancuchy

    def zlicz(conn_):
        wywolania.append(1)
        return oryginalne(conn_)

    monkeypatch.setattr(rv_nabycie, "_lancuchy", zlicz)
    pozycje = uslugi_skrzynka._pozycje_vat_ue(cfg, conn, "2026-12", date(2026, 12, 20))

    assert len(wywolania) == 1
    assert len(pozycje) == 3


# --- WNT z art. 11 ust. 1 -----------------------------------------------------------


def test_wnt_10000_zl_23_procent_z_pelnym_odliczeniem(cfg_i_baza):
    cfg, conn = cfg_i_baza

    wynik = uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="DE",
        nr_vat_ue="DE123456789",
        wartosc="10000,00",
        stawka="23",
        odliczenie="tak",
    )

    assert wynik.podstawa == "art. 11 ust. 1"
    assert wynik.kwoty == {
        "k_23": Decimal("10000.00"),
        "k_24": Decimal("2300.00"),
        "k_42": Decimal("10000.00"),
        "k_43": Decimal("2300.00"),
    }
    jpk = dane.zbierz(conn, "2027-05")
    assert (jpk.k_23, jpk.k_24, jpk.k_42, jpk.k_43) == (
        Decimal("10000.00"),
        Decimal("2300.00"),
        Decimal("10000.00"),
        Decimal("2300.00"),
    )
    assert [w.dokument_zakupu for w in jpk.zakup] == ["WEW"]
    assert vat_dane.zbierz(conn, "2027-05").pozycje == {("WNT", "DE", "123456789", 1): 10000}


def test_wnt_bez_prawa_do_odliczenia_nie_wchodzi_do_k42_k43(cfg_i_baza):
    cfg, conn = cfg_i_baza

    wynik = uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="DE",
        nr_vat_ue="DE123456789",
        wartosc="10000,00",
        stawka="23",
        odliczenie="nie",
    )

    assert wynik.kwoty == {"k_23": Decimal("10000.00"), "k_24": Decimal("2300.00")}
    jpk = dane.zbierz(conn, "2027-05")
    assert (jpk.k_42, jpk.k_43) == (Decimal("0"), Decimal("0"))
    assert len(jpk.zakup) == 0


# --- Wyłączenie z art. 13 ust. 4: naprawa bez WDT ----------------------------------


def test_przemieszczenie_do_naprawy_nie_jest_wdt_i_ma_ewidencje(cfg_i_baza):
    cfg, conn = cfg_i_baza

    wynik = uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wylaczenie",
        data="2027-05-02",
        kraj="DE",
        wartosc="3000,00",
        punkt="6",
        data_powrotu="2027-05-20",
        opis="Maszyna do naprawy",
        ilosc="1 szt.",
    )

    assert wynik.podstawa == "art. 13 ust. 4 pkt 6"
    assert wynik.kwoty == {}
    assert wynik.powod_braku_vat is not None
    assert "art. 109 ust. 9 i 10" in wynik.powod_braku_vat
    assert conn.execute(
        "SELECT data_powrotu, nr_vat_ue FROM rejestr_vat_przemieszczenie WHERE id = 1"
    ).fetchone() == ("2027-05-20", None)
    # Brak WDT w JPK i w VAT-UE: VAT 0 zł, nic do informacji.
    assert dane.zbierz(conn, "2027-05").k_21 == Decimal("0")
    assert len(dane.zbierz(conn, "2027-05").sprzedaz) == 0
    assert vat_dane.zbierz(conn, "2027-05").pozycje == {}


def test_wylaczenie_pkt_8_ponad_24_miesiace_to_odmowa(cfg_i_baza, monkeypatch):
    """Pkt 8 zwalnia czasowe użycie najwyżej przez 24 miesiące (art. 13 ust. 4 pkt 8). Wyjazd 2.05.2027:
    powrót 2.05.2029 (dokładnie 24 miesiące) przechodzi, powrót 2.11.2029 (30 miesięcy) to odmowa bez zapisu."""
    cfg, conn = cfg_i_baza
    # Powrót 2.11.2029 nie może być w przyszłości względem zegara, bo wtedy odmowa byłaby z tego powodu.
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2030, 1, 1))
    with pytest.raises(NieprawidloweDaneError, match="24 miesiące"):
        uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn, kontekst=_kontekst(), rodzaj="wylaczenie", data="2027-05-02", kraj="DE", wartosc="3000,00",
            punkt="8", data_powrotu="2029-11-02", opis="Maszyna", ilosc="1 szt.",
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0

    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), rodzaj="wylaczenie", data="2027-05-02", kraj="DE", wartosc="3000,00",
        punkt="8", data_powrotu="2029-05-02", opis="Maszyna", ilosc="1 szt.",
    )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 1


def test_skrzynka_pokazuje_wylaczenie_pkt_8_po_terminie_24_miesiecy(cfg_i_baza):
    """Wyjazd 2.05.2026 (pkt 8): termin 24 miesięcy to 2.05.2028. Skrzynka liczona 1.06.2028 (zegar z fixture) ma pozycję
    po terminie z drogą ustania albo powrotu. Ręcznie: od 2.05.2026 do 1.06.2028 mija 25 miesięcy, więc termin 24
    miesięcy już minął."""
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn, data="2026-05-02", punkt="8", wartosc="3000,00")

    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2028, 6, 1))

    pozycje = [p for p in wynik.pozycje if p.identyfikator.startswith("wylaczenie-pkt-8:")]
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin == date(2028, 5, 2)
    assert "do 2028-05-02" in pozycja.zdanie
    assert "rejestr-vat wylaczenie ustanie" in pozycja.naprawa
    assert "rejestr-vat wylaczenie powrot" in pozycja.naprawa


def test_wylaczenie_z_punktem_innym_niz_6_7_8_idzie_fakturą(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError, match="pkt 1"):
        uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn, kontekst=_kontekst(), rodzaj="wylaczenie", data="2027-05-02", kraj="DE", wartosc="3000,00", punkt="1"
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


# --- Odmowy: brak danych to odmowa, nie wartość domyślna ---------------------------


@pytest.mark.parametrize(
    "kwargs, fragment",
    [
        ({"rodzaj": "wdt", "kraj": "DE", "wartosc": "100,00"}, "numer VAT UE"),
        ({"rodzaj": "wdt", "kraj": "DE", "wartosc": "100,00", "nr_vat_ue": "FR123456789"}, "prefiksu"),
        ({"rodzaj": "wdt", "kraj": "PL", "wartosc": "100,00", "nr_vat_ue": "PL1234567890"}, "UE innym niż Polska"),
        ({"rodzaj": "wdt", "kraj": "DE", "wartosc": "0,00", "nr_vat_ue": "DE123456789"}, "większa od zera"),
        ({"rodzaj": "wdt", "kraj": "DE", "wartosc": "100,00", "nr_vat_ue": "DE123456789", "stawka": "23"}, "0 %"),
        ({"rodzaj": "wnt", "kraj": "DE", "wartosc": "100,00", "nr_vat_ue": "DE123456789", "odliczenie": "tak"}, "stawki krajowej"),
        ({"rodzaj": "wnt", "kraj": "DE", "wartosc": "100,00", "nr_vat_ue": "DE123456789", "stawka": "23"}, "odliczenia"),
    ],
)
def test_przemieszczenie_bez_danych_przepisu_jest_odmowa(cfg_i_baza, kwargs, fragment):
    cfg, conn = cfg_i_baza
    wejscie = {"kontekst": _kontekst(), "data": "2027-03-15"} | kwargs
    with pytest.raises(NieprawidloweDaneError, match=fragment):
        uslugi_rejestr_vat.zapisz_przemieszczenie(cfg, conn, **wejscie)
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_wnt_bez_odliczenia_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError, match="pelne, czesciowe albo brak"):
        uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            rodzaj="wnt",
            data="2027-04-20",
            kraj="DE",
            nr_vat_ue="DE123456789",
            wartosc="100,00",
            stawka="23",
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_wnt_czesciowe_60_procent_daje_k_43_1380(cfg_i_baza):
    """WNT 10 000,00 zł × 23 % = K_24 2 300,00 zł. Proporcja 0,6: K_42 = 10 000,00 (netto w pełnej wysokości),
    K_43 = 2 300,00 × 0,6 = 1 380,00 zł. Przy pełnym prawie K_43 byłoby 2 300,00 (zawyżenie o 920,00 zł)."""
    cfg, conn = cfg_i_baza
    wynik = uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="DE",
        nr_vat_ue="DE123456789",
        wartosc="10000,00",
        stawka="23",
        odliczenie="czesciowe",
        proporcja="0,6",
    )
    assert wynik.podatek == Decimal("2300.00")
    assert wynik.kwoty == {
        "k_23": Decimal("10000.00"),
        "k_24": Decimal("2300.00"),
        "k_42": Decimal("10000.00"),
        "k_43": Decimal("1380.00"),
    }
    assert conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43 FROM rejestr_vat_przemieszczenie"
    ).fetchone() == ("czesciowe", "0.6", "1380.00")
    jpk = dane.zbierz(conn, "2027-05")
    assert (jpk.k_23, jpk.k_24, jpk.k_42, jpk.k_43) == (
        Decimal("10000.00"),
        Decimal("2300.00"),
        Decimal("10000.00"),
        Decimal("1380.00"),
    )


def test_wnt_z_grecji_niesie_prefiks_el_w_obu_ewidencjach(cfg_i_baza):
    """Grecja w JPK ma prefiks VAT UE `EL`, a kod ISO `GR` schema wyklucza. WNT 10 000,00 zł × 23 % z pełnym prawem
    do odliczenia: K_23 10 000,00, K_24 2 300,00, K_42 10 000,00, K_43 2 300,00. Kod kraju w obu wierszach to `EL`."""
    cfg, conn = cfg_i_baza
    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="GR",
        nr_vat_ue="EL123456789",
        wartosc="10000,00",
        stawka="23",
        odliczenie="tak",
    )
    jpk = dane.zbierz(conn, "2027-05")
    assert [w.kod_kraju_tin for w in jpk.sprzedaz] == ["EL"]
    assert [w.kod_kraju_tin for w in jpk.zakup] == ["EL"]
    assert (jpk.k_42, jpk.k_43) == (Decimal("10000.00"), Decimal("2300.00"))


def test_wnt_czesciowe_bez_proporcji_jest_odmowa_bez_zapisu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError, match="wymaga proporcji"):
        uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            rodzaj="wnt",
            data="2027-04-20",
            kraj="DE",
            nr_vat_ue="DE123456789",
            wartosc="10000,00",
            stawka="23",
            odliczenie="czesciowe",
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_proporcja_przy_pelnym_prawie_do_odliczenia_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError, match="wyłącznie przy częściowym"):
        uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            rodzaj="wnt",
            data="2027-04-20",
            kraj="DE",
            nr_vat_ue="DE123456789",
            wartosc="10000,00",
            stawka="23",
            odliczenie="tak",
            proporcja="0,6",
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_numeracja_wew_przemieszczenie_przed_dokumentem_wewnetrznym_dostaje_0002(cfg_i_baza, monkeypatch):
    # Dokument WEW z 20.03.2027 jest z przyszłości względem zegara CI, więc zegar programu stoi po nim.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0).astimezone())
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    uslugi_rejestr_vat.zapisz_dokument_wewnetrzny(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="przekazanie",
        data_zdarzenia="2027-03-20",
        nazwa_odbiorcy="Anna Nowak",
        wartosc="500,00",
        stawka="23",
        odliczenie="tak",
    )
    # Oba dokumenty z jednej numeracji: drugi dostaje 0002, a nie powtórzony 0001.
    assert tuple(conn.execute(
        "SELECT dowod_sprzedazy FROM rejestr_vat_wewnetrzny"
    ).fetchone()) == ("WEW/2027/0002",)


def test_lp_zakupu_jest_ciagly_po_wnt_przemieszczenia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-05-03")
    rv_model.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    # WNT 20.04 ma obowiązek 15.05, więc trafia w ten sam JPK co zwykły zakup z maja.
    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="DE",
        nr_vat_ue="DE123456789",
        wartosc="10000,00",
        stawka="23",
        odliczenie="tak",
    )

    jpk = dane.zbierz(conn, "2027-05")
    assert [w.lp for w in jpk.zakup] == [1, 2]
    assert jpk.zakup[0].dokument_zakupu == "WEW"


# --- Call-off z Polski (art. 13h-13l) -----------------------------------------------


def test_powrot_zamyka_wysylke_bez_wdt(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)

    uslugi_rejestr_vat.powrot_call_off(conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-08-15")

    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert wiersz.zamknieta
    assert wiersz.zwrocone == Decimal("15000.00")
    # Po powrocie termin nie daje WDT: rozliczenie odmawia, a JPK za luty 2028 nic nie zalega.
    with pytest.raises(NieprawidloweDaneError, match="zamknięta"):
        uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-03-01")
    assert rv_przemieszczenia.zaleglosci(conn, "2028-02") == ()
    assert dane.zbierz(conn, "2028-02").k_21 == Decimal("0")
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_powrot_po_terminie_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="Powrót towaru musi być w terminie"):
        uslugi_rejestr_vat.powrot_call_off(conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2028-01-11")
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).zamknieta is False


def test_rozliczenie_z_przyszla_data_jest_odmowa(cfg_i_baza, monkeypatch):
    """Wysyłka 10.01.2027 ma termin 10.01.2028, WDT z art. 13 ust. 3 dnia 11.01.2028. Rozliczenie wpisane
    w marcu 2027 z datą 11.01.2028 zapisałoby WDT z przyszłości i zamknęłoby wysyłkę. Odmowa; gdy dzień
    nadejdzie, to samo rozliczenie przechodzi."""
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł, termin 10.01.2028
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 3, 15))
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11")
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).zamknieta is False

    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2028, 1, 11))
    uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11")
    # WDT 15 000 zł dnia 11.01.2028, obowiązek 15.02.2028, więc JPK za luty.
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2028-02").k_21 == Decimal("15000.00")


def test_czesciowy_powrot_zostawia_reszte_wysylki_otwarta(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł

    uslugi_rejestr_vat.powrot_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-08-15", wartosc="4000,00"
    )

    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert (wiersz.zwrocone, wiersz.pozostalo, wiersz.zamknieta) == (
        Decimal("4000.00"),
        Decimal("11000.00"),
        False,
    )
    assert [w.id for w in rv_przemieszczenia.otwarte(conn)] == [id_wysylki]
    # Reszta 11 000 zł po terminie jest WDT z art. 13 ust. 3, a nie cała wysyłka 15 000 zł.
    uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11")
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2028-02").k_21 == Decimal("11000.00")


def test_powrot_i_ustanie_nie_przekrocza_pozostalej_wartosci(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł

    with pytest.raises(NieprawidloweDaneError, match="przekracza"):
        uslugi_rejestr_vat.powrot_call_off(
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-08-15", wartosc="15000,01"
        )
    with pytest.raises(NieprawidloweDaneError, match="przekracza"):
        uslugi_rejestr_vat.ustanie_call_off(
            cfg,
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="utrata", wartosc="15000,01"
        )
    with pytest.raises(NieprawidloweDaneError, match="większą od zera"):
        uslugi_rejestr_vat.powrot_call_off(
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-08-15", wartosc="0"
        )
    # Odmowy nie zapisują ani zdarzenia, ani WDT.
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).pozostalo == Decimal("15000.00")


def test_czesciowe_ustanie_daje_wdt_za_czesc_a_reszta_wraca(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł

    _id_przem, dowod, _uwaga = uslugi_rejestr_vat.ustanie_call_off(
        cfg,
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="utrata", wartosc="1000,00"
    )

    assert dowod == "WEW/2027/0001"
    # WDT za utracone 1 000 zł, obowiązek 15.10.2027, więc okres 2027-10.
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2027-10").k_21 == Decimal("1000.00")
    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert (wiersz.wdt, wiersz.pozostalo, wiersz.zamknieta) == (Decimal("1000.00"), Decimal("14000.00"), False)

    # Reszta 14 000 zł wraca w terminie: bez WDT, a wysyłka się zamyka.
    uslugi_rejestr_vat.powrot_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-02", wartosc="14000,00"
    )
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).zamknieta
    assert rv_przemieszczenia.zaleglosci(conn, "2028-02") == ()
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 1


def test_po_czesciowym_ustaniu_rozliczenie_bierze_tylko_reszte(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł

    uslugi_rejestr_vat.ustanie_call_off(
        cfg,
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="zbycie", wartosc="1000,00"
    )
    uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11")

    # Dwa WDT z jednej wysyłki: 1 000 zł za ustanie w październiku 2027 i 14 000 zł za resztę w lutym 2028.
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2027-10").k_21 == Decimal("1000.00")
    assert dane.zbierz(conn, "2028-02").k_21 == Decimal("14000.00")
    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert (wiersz.wdt, wiersz.pozostalo, wiersz.zamknieta) == (Decimal("15000.00"), Decimal("0.00"), True)


def test_ustanie_warunkow_daje_wdt_dnia_zdarzenia_i_zamyka_wysylke(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)

    id_przem, dowod, _uwaga = uslugi_rejestr_vat.ustanie_call_off(
        cfg,
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="utrata"
    )

    assert dowod == "WEW/2027/0001"
    # WDT z dnia zdarzenia (art. 13k ust. 4), obowiązek 15.10.2027, więc okres 2027-10.
    assert tuple(
        conn.execute(
            "SELECT data_przemieszczenia, okres, rodzaj, podstawa, k_21, call_off_id "
            "FROM rejestr_vat_przemieszczenie WHERE id = ?",
            (id_przem,),
        ).fetchone()
    ) == (
        "2027-09-01",
        "2027-10",
        "wdt",
        "art. 13 ust. 3 (art. 13k ust. 1, art. 13k ust. 4)",
        "15000.00",
        id_wysylki,
    )
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2027-10").k_21 == Decimal("15000.00")
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).zamknieta
    with pytest.raises(NieprawidloweDaneError, match="zamknięta"):
        uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-03-01")


def test_ustanie_z_nieznanym_powodem_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="nie jest znany"):
        uslugi_rejestr_vat.ustanie_call_off(
            cfg,
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="inny"
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_czesciowe_przejecie_zmniejsza_wartosc_do_rozliczenia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł

    uslugi_rejestr_vat.przejecie_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-06-30", wartosc="4000,00"
    )
    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert (wiersz.przejete, wiersz.pozostalo, wiersz.zamknieta) == (Decimal("4000.00"), Decimal("11000.00"), False)
    # Przejecie większe niż pozostała wartość to odmowa.
    with pytest.raises(NieprawidloweDaneError, match="przekracza"):
        uslugi_rejestr_vat.przejecie_call_off(
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-07-01", wartosc="11000,01"
        )

    # Po terminie rozlicza się tylko pozostałe 11 000 zł (art. 13l ust. 1 dotyczy towaru nieprzejętego).
    _id_przem, dowod, _uwaga = uslugi_rejestr_vat.rozlicz_call_off(
        cfg,
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
    )
    assert dowod == "WEW/2028/0001"
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2028-02").k_21 == Decimal("11000.00")


def test_call_off_termin_12_miesiecy_i_wdt_dnia_nastepnego(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert wiersz.termin == date(2028, 1, 10)
    assert wiersz.konwersja == date(2028, 1, 11)

    # Termin jeszcze trwa: rozliczenie przed końcem terminu to odmowa.
    with pytest.raises(NieprawidloweDaneError, match="2028-01-10"):
        uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-10")

    # WDT z 11.01.2028 ma obowiązek 15.02.2028 (art. 20): JPK i VAT-UE za luty odmawiają, za styczeń jeszcze nie.
    with pytest.raises(NieprawidloweDaneError, match="2028-02"):
        dane.zbierz(conn, "2028-02")
    # Odmowa VAT-UE jest przy generowaniu informacji, a odczyt stanu `zbierz` już jej nie zgłasza.
    with pytest.raises(NieprawidloweDaneError, match="2028-02"):
        uslugi_vat_ue.generuj(cfg, conn, "2028-02", "VAT-UE", kontekst=_kontekst())
    # Za styczeń ani JPK, ani VAT-UE nie odmawiają: nie ma tam żadnej dostawy, a zaległość siedzi w lutym.
    dane.zbierz(conn, "2028-01")
    assert vat_dane.zbierz(conn, "2028-01").pozycje == {}

    id_przem, dowod, _uwaga = uslugi_rejestr_vat.rozlicz_call_off(
        cfg,
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
    )
    assert dowod == "WEW/2028/0001"
    assert tuple(
        conn.execute(
            "SELECT data_przemieszczenia, okres, rodzaj, podstawa, nr_vat_ue, k_21, call_off_id "
            "FROM rejestr_vat_przemieszczenie WHERE id = ?",
            (id_przem,),
        ).fetchone()
    ) == (
        "2028-01-11",
        "2028-02",
        "wdt",
        "art. 13 ust. 3 (art. 13l ust. 1)",
        "DE123456789",
        "15000.00",
        id_wysylki,
    )
    _dowod_w_dniu_przemieszczenia_dla_wdt(conn)
    assert dane.zbierz(conn, "2028-02").k_21 == Decimal("15000.00")
    assert vat_dane.zbierz(conn, "2028-02").pozycje == {("WDT", "DE", "123456789", 1): 15000}


def test_wysylka_za_styczen_2027_jest_w_vat_ue_grupa4_bez_kwoty(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn)

    assert vat_dane.zbierz(conn, "2027-01").pozycje == {("CO", "DE", "987654321", 1): 1}
    # W 2027 nie ma WDT z tej wysyłki, JPK za styczeń 2027 jest bez K_21.
    assert dane.zbierz(conn, "2027-01").k_21 == Decimal("0")

    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-01", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Ca>DE</P_Ca>" in xml
    assert b"<P_Cb>987654321</P_Cb>" in xml
    assert b"<P_Cd>1</P_Cd>" in xml


def test_powrot_towaru_jest_w_vat_ue_grupa4_z_p_cd_2_w_miesiacu_powrotu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # wysyłka 10.01.2027
    uslugi_rejestr_vat.powrot_call_off(conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-08-15")

    # Sierpień: powrót to pozycja grupy 4 z P_Cd = 2 (art. 100 ust. 3 pkt 2). Wysyłka zostaje w styczniu z P_Cd = 1.
    assert vat_dane.zbierz(conn, "2027-08").pozycje == {("CO", "DE", "987654321", 2): 1}
    assert vat_dane.zbierz(conn, "2027-01").pozycje == {("CO", "DE", "987654321", 1): 1}

    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-08", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Cd>2</P_Cd>" in xml
    assert b"<P_Cd>1</P_Cd>" not in xml
    # Migracja 0290 pozwala zapisać flagę 2 przy grupie CO w tabeli informacji.
    zapisane = [tuple(w) for w in conn.execute("SELECT grupa, flaga FROM vat_ue_informacja_pozycja")]
    assert ("CO", 2) in zapisane


def test_przejecie_w_terminie_zamyka_wysylke_i_blokuje_rozliczenie(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn, data_wysylki="2027-02-01", data_wprowadzenia="2027-02-01")

    uslugi_rejestr_vat.przejecie_call_off(conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-06-30")

    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).przejete == Decimal("15000.00")
    with pytest.raises(NieprawidloweDaneError, match="zamknięta"):
        uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-03-01")
    # Przejęta wysyłka nie zalega w okresie konwersji.
    assert rv_przemieszczenia.zaleglosci(conn, "2028-02") == ()
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_przejecie_po_terminie_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn, data_wysylki="2027-03-01", data_wprowadzenia="2027-03-01")

    with pytest.raises(NieprawidloweDaneError, match="Termin przejęcia minął"):
        uslugi_rejestr_vat.przejecie_call_off(
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2028-03-02"
        )


def test_wysylka_bez_numeru_nabywcy_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError, match="numer VAT UE nabywcy"):
        _wysylka(cfg, conn, nr_vat_nabywcy="")
    assert _liczba(conn, "rejestr_vat_call_off") == 0


def test_skrzynka_pokazuje_wysylke_po_terminie(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)

    assert uslugi_skrzynka._pozycje_call_off(conn, date(2028, 1, 10)) == ()
    pozycje = uslugi_skrzynka._pozycje_call_off(conn, date(2028, 1, 11))
    assert [(p.identyfikator, p.termin) for p in pozycje] == [
        (f"call-off-po-terminie:{id_wysylki}", date(2028, 1, 11))
    ]


def test_skrzynka_po_czesciowym_przejeciu_podaje_pozostala_wartosc(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł
    uslugi_rejestr_vat.przejecie_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-06-30", wartosc="4000,00"
    )

    # Po terminie pozostałe 11 000 zł jest WDT. Skrzynka nie może podawać całych 15 000 zł, bo przejęte 4 000 zł by
    # wtedy wyszło dwa razy (raz z przejęcia fakturą, raz z WDT).
    pozycje = uslugi_skrzynka._pozycje_call_off(conn, date(2028, 1, 11))
    assert len(pozycje) == 1
    assert "pozostała wartość wysyłki jest WDT" in pozycje[0].zdanie
    assert "11000.00 zł" in pozycje[0].zdanie
    assert "15000.00" not in pozycje[0].zdanie
    # Powrót i ustanie z datą w terminie są w naprawie obok rozliczenia.
    assert "`rejestr-vat call-off powrot`" in pozycje[0].naprawa
    assert "`rejestr-vat call-off ustanie`" in pozycje[0].naprawa


# --- CLI ----------------------------------------------------------------------------


def test_cli_call_off_dodaj_i_wdt_po_terminie(repo):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--opis", "pompy hydrauliczne",
                             "--ilosc", "120 sztuk"]) == 0

    assert main(argumenty + ["rozlicz", "--id", "1", "--na-dzien", "2028-01-11"]) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT dowod_sprzedazy, k_21 FROM rejestr_vat_przemieszczenie").fetchone() == (
            "WEW/2028/0001",
            "15000.00",
        )
    finally:
        conn.close()


def test_cli_call_off_lista_pokazuje_otwarta_wysylke_i_pusta_po_rozliczeniu(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--opis", "pompy hydrauliczne",
                             "--ilosc", "120 sztuk"]) == 0
    capsys.readouterr()

    # Lista czyta wysyłki otwarte: wysyłka z 10.01.2027 ma termin 12 miesięcy (10.01.2028), WDT dnia następnego.
    assert main(argumenty + ["lista"]) == 0
    wydruk = capsys.readouterr().out
    assert wydruk == (
        "id=1 nabywca=Muster GmbH DE987654321 wartosc=15000.00 pozostalo=15000.00 "
        "termin=2028-01-10 konwersja=2028-01-11\n"
    )

    assert main(argumenty + ["rozlicz", "--id", "1", "--na-dzien", "2028-01-11"]) == 0
    capsys.readouterr()
    assert main(argumenty + ["lista"]) == 0
    assert capsys.readouterr().out == "Brak otwartych wysyłek call-off.\n"


def test_cli_przejecie_wypisuje_polskie_slowo(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--opis", "pompy hydrauliczne",
                             "--ilosc", "120 sztuk"]) == 0
    capsys.readouterr()

    assert main(argumenty + ["przejecie", "--id", "1", "--data", "2027-06-30"]) == 0
    assert capsys.readouterr().out.startswith("Zapisano przejęcie wysyłki call-off id=1 z dnia 2027-06-30")
    # Bez --wartosc przejęcie bierze całą pozostałą wartość 15 000,00 zł i zapisuje ją w zdarzeniu.
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        zdarzenia = conn.execute(
            "SELECT rodzaj, wartosc FROM rejestr_vat_call_off_zdarzenie WHERE call_off_id = 1"
        ).fetchall()
        assert [(z[0], Decimal(z[1])) for z in zdarzenia] == [("przejecie", Decimal("15000.00"))]
    finally:
        conn.close()


def test_cli_powrot_czesciowy_zostawia_wysylke_na_liscie(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--opis", "pompy hydrauliczne",
                             "--ilosc", "120 sztuk"]) == 0
    capsys.readouterr()

    # Złoty przypadek: wróciło 4 000 zł z 15 000 zł. Wysyłka zostaje na liście z pozostałą kwotą 11 000 zł.
    assert main(argumenty + ["powrot", "--id", "1", "--data", "2027-08-15", "--wartosc", "4000,00"]) == 0
    capsys.readouterr()
    assert main(argumenty + ["lista"]) == 0
    assert capsys.readouterr().out == (
        "id=1 nabywca=Muster GmbH DE987654321 wartosc=15000.00 pozostalo=11000.00 "
        "termin=2028-01-10 konwersja=2028-01-11\n"
        "zdarzenie=1 wysylka=1 powrot data=2027-08-15 wartosc=4000.00 "
        "(anuluj: call-off anuluj-zdarzenie --id 1)\n"
    )


def test_cli_przemieszczenie_wdt_zapisuje_wiersz(repo):
    _profil_vat_w_repo(repo)
    assert main(
        [
            "--config", str(repo / "config.toml"), "rejestr-vat", "przemieszczenie",
            "--rodzaj", "wdt", "--data", "2027-03-15", "--kraj", "DE",
            "--nr-vat-ue", "DE123456789", "--wartosc", "20000,00",
        ]
    ) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT dowod_sprzedazy, k_21 FROM rejestr_vat_przemieszczenie").fetchone() == (
            "WEW/2027/0001",
            "20000.00",
        )
    finally:
        conn.close()


def test_cli_wnt_czesciowe_z_proporcja_zapisuje_k_43(repo):
    _profil_vat_w_repo(repo)
    assert main(
        [
            "--config", str(repo / "config.toml"), "rejestr-vat", "przemieszczenie",
            "--rodzaj", "wnt", "--data", "2027-04-20", "--kraj", "DE", "--nr-vat-ue", "DE123456789",
            "--wartosc", "10000,00", "--stawka", "23", "--odliczenie", "czesciowe", "--proporcja", "0,6",
        ]
    ) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute(
            "SELECT k_24, k_42, k_43, proporcja_odliczenia FROM rejestr_vat_przemieszczenie"
        ).fetchone() == ("2300.00", "10000.00", "1380.00", "0.6")
    finally:
        conn.close()


# --- status VAT przy WDT, WNT i call-off (art. 13 ust. 6 ustawy o VAT) ------------------------


def test_wdt_firmy_zwolnionej_z_art_113_jest_odmowa_bez_zapisu(tmp_path):
    cfg, conn = _baza_z_profilem_vat(tmp_path, "zwolniony")
    try:
        with pytest.raises(
            NieprawidloweDaneError,
            match="Przemieszczenie WDT na 2027-03-15 wymaga statusu czynnego VAT, a firma ma status zwolniony",
        ):
            _wdt(cfg, conn)
        assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0
    finally:
        conn.close()


def test_wnt_firmy_zwolnionej_jest_odmowa_nawet_z_prawem_do_odliczenia(tmp_path):
    cfg, conn = _baza_z_profilem_vat(tmp_path, "zwolniony")
    try:
        with pytest.raises(NieprawidloweDaneError, match="Przemieszczenie WNT na 2027-03-15 wymaga statusu czynnego VAT"):
            uslugi_rejestr_vat.zapisz_przemieszczenie(
                cfg,
                conn,
                kontekst=_kontekst(),
                rodzaj="wnt",
                data="2027-03-15",
                kraj="DE",
                nr_vat_ue="DE123456789",
                wartosc="10000,00",
                stawka="23",
                odliczenie="tak",
            )
        assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0
    finally:
        conn.close()


def test_wylaczenie_firmy_zwolnionej_zostaje_zapisane(tmp_path):
    """Wyłączenie z art. 13 ust. 4 nie jest WDT, więc status VAT go nie blokuje."""
    cfg, conn = _baza_z_profilem_vat(tmp_path, "zwolniony")
    try:
        wynik = uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            rodzaj="wylaczenie",
            data="2027-03-15",
            kraj="DE",
            wartosc="5000,00",
            punkt="6",
            opis="Pompa",
            ilosc="1 szt.",
        )
        assert wynik.rodzaj == "wylaczenie"
        assert _liczba(conn, "rejestr_vat_przemieszczenie") == 1
    finally:
        conn.close()


def test_wysylka_call_off_firmy_zwolnionej_jest_odmowa_bez_zapisu(tmp_path):
    cfg, conn = _baza_z_profilem_vat(tmp_path, "zwolniony")
    try:
        with pytest.raises(NieprawidloweDaneError, match="Wysyłka call-off na 2027-01-10 wymaga statusu czynnego VAT"):
            _wysylka(cfg, conn)
        assert _liczba(conn, "rejestr_vat_call_off") == 0
    finally:
        conn.close()


def test_rozliczenie_call_off_sprawdza_status_na_dzien_konwersji(tmp_path):
    """Wysyłka 10.01.2027 jest za czynnego. Termin 10.01.2028, WDT z art. 13 ust. 3 dnia 11.01.2028.
    Od 1.01.2028 firma jest zwolniona, więc WDT tego dnia jest odmową, a rozliczenie nie zapisuje wiersza."""
    cfg, conn = _baza_z_profilem_vat(tmp_path, "czynny")
    try:
        id_wysylki = _wysylka(cfg, conn)
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2028, 1, 1),
            forma_opodatkowania="liniowy",
            status_vat="zwolniony",
            # Zwolnienie wymaga odpowiedzi z art. 113 ust. 13; „brak” wyłączeń to pusta krotka (wymagaj_odpowiedzi_art113).
            wylaczenia_art113=(),
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
        with pytest.raises(NieprawidloweDaneError, match="na 2028-01-11 wymaga statusu czynnego VAT, a firma ma status zwolniony"):
            uslugi_rejestr_vat.rozlicz_call_off(
                cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
            )
        assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0
    finally:
        conn.close()


# --- anulowanie przemieszczeń i magazynu call-off (uwaga R006#1) ----------------------------
# Liczby policzone RĘCZNIE: WDT 20 000,00 zł z 15.03.2027, obowiązek 15.04.2027 (okres 2027-04);
# wysyłka 15 000,00 zł, termin 10.01.2028, WDT 11.01.2028 (okres 2028-02); powrót 4 000,00 zł z 15.08.2027.


def test_wdt_bez_dowodu_wywozu_nie_wchodzi_do_jpk_i_vat_ue_tylko_za_swoj_okres(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)  # WEW/2027/0001, 20 000 zł, obowiązek 15.04.2027, okres 2027-04
    # Bez dowodu dostawy nie ma w JPK ani VAT-UE za kwiecień: plik powstaje, a ostrzeżenie mówi, czego brakuje.
    jpk = dane.zbierz(conn, "2027-04")
    assert jpk.k_21 == Decimal("0")
    assert jpk.odmowy_pozycji == ()
    assert any("WEW/2027/0001" in o and "brak dowodu wywozu" in o for o in jpk.uwagi_pozycji)
    assert vat_dane.zbierz(conn, "2027-04").pozycje == {}
    # Okres bez tej WDT nie jest zmieniony.
    assert dane.zbierz(conn, "2027-05").k_21 == Decimal("0")


def test_dowod_wywozu_odmawia_nieistniejacego_drugiego_pustego_i_anulowanego(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="Brak przemieszczenia o numerze WEW/2027/0009"):
        _dowod(conn, "WEW/2027/0009")
    with pytest.raises(NieprawidloweDaneError, match="Podaj opis dowodu"):
        uslugi_rejestr_vat.zapisz_dowod_przemieszczenia(
            conn, kontekst=_kontekst(), numer="WEW/2027/0001", data_otrzymania="2027-05-10", dokument="   "
        )
    _dowod(conn)
    with pytest.raises(NieprawidloweDaneError, match="ma już dowód"):
        _dowod(conn)
    uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka"
    )
    with pytest.raises(NieprawidloweDaneError, match="zostało anulowane"):
        _dowod(conn)


def test_anulowany_wdt_znika_z_jpk_i_zostaje_z_numerem(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)  # WEW/2027/0001, 20 000 zł
    _dowod(conn, "WEW/2027/0001", "2027-05-10")
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("20000.00")

    numer = uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka: zła kwota"
    )

    assert numer == "Anulowano przemieszczenie WEW/2027/0001."
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("0")
    assert conn.execute(
        "SELECT dowod_sprzedazy, anulowany_powod FROM rejestr_vat_przemieszczenie"
    ).fetchone() == ("WEW/2027/0001", "pomyłka: zła kwota")


def test_drugi_identyczny_wpis_po_anulowaniu_pierwszego_zostaje_jeden(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    _wdt(cfg, conn)  # to samo polecenie dwa razy: 20 000 + 20 000 = 40 000 zł
    _dowod(conn, "WEW/2027/0001", "2027-05-10")
    _dowod(conn, "WEW/2027/0002", "2027-05-10")
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("40000.00")

    uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), dowod="WEW/2027/0002", powod="podwójny wpis"
    )

    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("20000.00")


def test_anulowanie_bez_powodu_i_drugi_raz_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    _dowod(conn, "WEW/2027/0001", "2027-05-10")
    with pytest.raises(NieprawidloweDaneError, match="wymaga powodu"):
        uslugi_rejestr_vat.anuluj_przemieszczenie(cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="  ")
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("20000.00")

    uslugi_rejestr_vat.anuluj_przemieszczenie(cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka")
    with pytest.raises(NieprawidloweDaneError, match="został już anulowany"):
        uslugi_rejestr_vat.anuluj_przemieszczenie(cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="znowu")
    assert conn.execute("SELECT anulowany_powod FROM rejestr_vat_przemieszczenie").fetchone() == ("pomyłka",)


def test_anulowanie_wdt_po_rozliczeniu_otwiera_wysylke_z_powrotem(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł
    uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11")
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).zamknieta

    uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), dowod="WEW/2028/0001", powod="rozliczono omyłkowo"
    )

    wiersz = rv_przemieszczenia.wiersz_call_off(conn, id_wysylki)
    assert (wiersz.pozostalo, wiersz.zamknieta) == (Decimal("15000.00"), False)
    # Wysyłka wróciła otwarta z WDT z art. 13 ust. 3 z 11.01.2028, więc JPK za 2028-02 odmawia: deklaracji
    # nie składa się z niezamkniętą konwersją. Zamknięcie wysyłki jest poza tym testem.
    with pytest.raises(NieprawidloweDaneError, match="Za 2028-02 nie można złożyć JPK ani VAT-UE"):
        dane.zbierz(conn, "2028-02")


def test_wysylka_z_niezanulowanym_wdt_nie_da_sie_anulowac(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    uslugi_rejestr_vat.rozlicz_call_off(cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11")

    with pytest.raises(NieprawidloweDaneError, match="niezanulowane wpisy: 1"):
        uslugi_rejestr_vat.anuluj_call_off(conn, kontekst=_kontekst(), call_off_id=id_wysylki, powod="błąd wysyłki")
    assert conn.execute("SELECT anulowany_powod FROM rejestr_vat_call_off").fetchone() == (None,)


def test_anulowanie_wysylki_bez_zdarzen_zdejmuje_ja_z_vat_ue(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn)
    assert vat_dane.zbierz(conn, "2027-01").pozycje == {("CO", "DE", "987654321", 1): 1}

    uslugi_rejestr_vat.anuluj_call_off(conn, kontekst=_kontekst(), call_off_id=1, powod="zły nabywca")

    assert vat_dane.zbierz(conn, "2027-01").pozycje == {}
    assert rv_przemieszczenia.otwarte(conn) == ()


def test_zapis_wnt_w_zamknietym_miesiacu_odmawia_bez_wiersza(cfg_i_baza):
    """WNT z 20.04.2027 ma obowiązek 15.05, więc wchodzi w maj. Maj zamknięty: odmowa, bez wiersza i bez numeru WEW."""
    cfg, conn = cfg_i_baza
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2027-05')")
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="jest zamknięty") as blad:
        uslugi_rejestr_vat.zapisz_przemieszczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            rodzaj="wnt",
            data="2027-04-20",
            kraj="DE",
            nr_vat_ue="DE123456789",
            wartosc="100000,00",
            stawka="23",
            odliczenie="tak",
        )

    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def _wiersze_csv(sciezka) -> list[dict[str, str]]:
    with sciezka.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_eksport_rejestru_ma_wnt_z_przemieszczenia_z_kwotami_jpk(cfg_i_baza, tmp_path):
    """WNT 100 000 zl z 20.04.2027 (23 %, prawo pelne) ma obowiazek 15.05, wiec okres 2027-05. Kwoty liczone recznie:
    100 000,00 x 23 % = 23 000,00. Eksport sprzedazy i zakupu ma te same kwoty co JPK, a rok z samym przemieszczeniem daje plik."""
    cfg, conn = cfg_i_baza
    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="DE",
        nr_vat_ue="DE123456789",
        wartosc="100000,00",
        stawka="23",
        odliczenie="tak",
    )
    jpk = dane.zbierz(conn, "2027-05")
    [sprzedaz_csv] = uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn)
    [zakup_csv] = uslugi_rejestr_vat.eksportuj_zakup(cfg, conn)

    assert [(w["k_23"], w["k_24"]) for w in _wiersze_csv(sprzedaz_csv)] == [("100000.00", "23000.00")]
    assert [(w["k_42"], w["k_43"]) for w in _wiersze_csv(zakup_csv)] == [("100000.00", "23000.00")]
    assert (jpk.k_23, jpk.k_24, jpk.k_42, jpk.k_43) == (
        Decimal("100000.00"),
        Decimal("23000.00"),
        Decimal("100000.00"),
        Decimal("23000.00"),
    )

    miesieczny = rv_eksport.eksportuj_zakup_okres(conn, "2027-05", tmp_path / "zakup-maj.csv")
    assert [w["k_43"] for w in _wiersze_csv(miesieczny)] == ["23000.00"]


def test_eksport_bez_nieanulowanego_wnt_nie_ma_pliku_roku(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wnt",
        data="2027-04-20",
        kraj="DE",
        nr_vat_ue="DE123456789",
        wartosc="100000,00",
        stawka="23",
        odliczenie="tak",
    )
    uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka"
    )

    assert uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn) == []
    assert uslugi_rejestr_vat.eksportuj_zakup(cfg, conn) == []


def _suma_csv(wiersze: list[dict[str, str]], kolumna: str) -> Decimal:
    return sum((Decimal(w[kolumna]) for w in wiersze if w[kolumna]), Decimal("0"))


def test_eksport_wdt_z_dowodem_w_terminie_to_k21_w_okresie_obowiazku(cfg_i_baza, tmp_path):
    """WDT 15.03.2027 ma obowiązek w kwietniu 2027. Dowód 10.05.2027 jest przed terminem 25.05.2027, więc 0 % w kwietniu.
    Ręcznie: K_21 = 10 000,00 zł. Eksport kwietnia i roku niesie ten wiersz, a suma równa się K_21 JPK za kwiecień."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")
    _dowod(conn, "WEW/2027/0001", "2027-05-10")

    kwiecien = _wiersze_csv(rv_eksport.eksportuj_sprzedaz_okres(conn, "2027-04", tmp_path / "kwiecien.csv"))
    assert [(w["okres"], w["dowod_sprzedazy"], w["k_21"], w["k_19"]) for w in kwiecien] == [
        ("2027-04", "WEW/2027/0001", "10000.00", "")
    ]
    assert _suma_csv(kwiecien, "k_21") == dane.zbierz(conn, "2027-04").k_21 == Decimal("10000.00")
    assert _wiersze_csv(rv_eksport.eksportuj_sprzedaz_okres(conn, "2027-06", tmp_path / "czerwiec.csv")) == []

    [rocznik] = uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn)
    assert [w["okres"] for w in _wiersze_csv(rocznik)] == ["2027-04"]


def test_eksport_wdt_bez_stawki_krajowej_nie_wchodzi_jak_do_jpk(cfg_i_baza, tmp_path):
    """Bez dowodu i bez stawki WDT nie ma w JPK (pozycja do uzupełnienia), więc nie ma też w eksporcie."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")

    assert _wiersze_csv(rv_eksport.eksportuj_sprzedaz_okres(conn, "2027-06", tmp_path / "czerwiec.csv")) == []
    assert len(dane.zbierz(conn, "2027-06").odmowy_pozycji) == 1


def test_eksport_wdt_bez_dowodu_ze_stawka_23_to_k19_i_k20_dwa_okresy_dalej(cfg_i_baza, tmp_path):
    """Bez dowodu kwiecień nie ma 0 %, a dostawa wykazuje się ze stawką krajową w czerwcu (art. 42 ust. 12 pkt 2).
    Ręcznie: 10 000,00 zł × 23 % = 2 300,00 zł VAT. Eksport kwietnia jest pusty, czerwiec niesie K_19 i K_20 i zgadza się z JPK."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23"
    )

    assert _wiersze_csv(rv_eksport.eksportuj_sprzedaz_okres(conn, "2027-04", tmp_path / "kwiecien.csv")) == []
    czerwiec = _wiersze_csv(rv_eksport.eksportuj_sprzedaz_okres(conn, "2027-06", tmp_path / "czerwiec.csv"))
    assert [(w["dowod_sprzedazy"], w["k_19"], w["k_20"], w["k_21"]) for w in czerwiec] == [
        ("WEW/2027/0001", "10000.00", "2300.00", "")
    ]
    jpk = dane.zbierz(conn, "2027-06")
    assert (jpk.k_19, jpk.k_20) == (Decimal("10000.00"), Decimal("2300.00"))
    assert (_suma_csv(czerwiec, "k_19"), _suma_csv(czerwiec, "k_20")) == (jpk.k_19, jpk.k_20)


def test_eksport_rok_z_wdt_wykazanym_dopiero_w_nastepnym_roku_daje_plik_tylko_dla_tego_roku(cfg_i_baza):
    """WDT 15.11.2027 ma obowiązek w grudniu 2027. Bez dowodu wykazuje się ze stawką krajową w lutym 2028 (grudzień + 2).
    Rok 2027 nie ma wiersza WDT, więc plik za 2027 nie powstaje. Plik za 2028 niesie K_19 5 000,00 i K_20 1 150,00 (5 000,00 × 23 %)."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2027-11-15", wartosc="5000,00")
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23"
    )

    pliki = uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn)

    assert [p.name for p in pliki] == ["rejestr-vat-sprzedaz-2028.csv"]
    assert [(w["okres"], w["k_19"], w["k_20"]) for w in _wiersze_csv(pliki[0])] == [("2028-02", "5000.00", "1150.00")]


def _zloz_recznie(conn, rodzaj: str, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, '2027-04-20', 'przyjete', 'recznie')",
        (rodzaj, okres),
    )
    conn.commit()


def test_anulowanie_wysylki_z_marca_przy_zlozonym_vat_ue_mowi_o_korekcie_vat_ue_nie_jpk(cfg_i_baza, vat_ue_zlozony):
    """JPK za marzec jest też złożony, a komunikat i tak mówi tylko o VAT-UE: wysyłka call-off idzie do grupy 4
    VAT-UE, a nie do ewidencji JPK."""
    cfg, conn = cfg_i_baza
    _zloz_recznie(conn, "JPK_V7M", "2027-03")
    vat_ue_zlozony(("pozycja",), okres_zlozony="2027-03")
    _wysylka(cfg, conn, data_wysylki="2027-03-10", data_wprowadzenia="2027-03-10")

    komunikat = uslugi_rejestr_vat.anuluj_call_off(conn, kontekst=_kontekst(), call_off_id=1, powod="zły nabywca")

    assert "korektę VAT-UE" in komunikat
    assert "(art. 101 ustawy o VAT)" in komunikat
    assert "JPK" not in komunikat
    assert "art. 109" not in komunikat


def test_anulowanie_wysylki_z_marca_bez_zlozonego_vat_ue_nie_dopisuje_korekty(cfg_i_baza, monkeypatch):
    cfg, conn = cfg_i_baza
    _zloz_recznie(conn, "JPK_V7M", "2027-03")
    monkeypatch.setattr(uslugi_vat_ue, "zlozona", lambda _conn, _okres: False)
    _wysylka(cfg, conn, data_wysylki="2027-03-10", data_wprowadzenia="2027-03-10")

    komunikat = uslugi_rejestr_vat.anuluj_call_off(conn, kontekst=_kontekst(), call_off_id=1, powod="zły nabywca")

    assert komunikat == "Anulowano wysyłkę call-off 1."


def test_anulowanie_wylaczenia_nie_dopisuje_zdania_o_jpk_ani_vat_ue(cfg_i_baza, monkeypatch):
    """Wyłączenie z art. 13 ust. 4 nie ma kwot i nie wchodzi do JPK ani VAT-UE, więc komunikat nie mówi o korekcie."""
    cfg, conn = cfg_i_baza
    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), rodzaj="wylaczenie", data="2027-05-02", kraj="DE", wartosc="3000,00",
        punkt="6", opis="Maszyna", ilosc="1 szt.",
    )
    _zloz_recznie(conn, "JPK_V7M", "2027-05")
    monkeypatch.setattr(uslugi_vat_ue, "zlozona", lambda _conn, _okres: True)

    komunikat = uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg,
        conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka"
    )

    assert komunikat == "Anulowano przemieszczenie WEW/2027/0001."


def test_anulowany_powrot_wraca_do_pozostalej_wartosci_wysylki(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # 15 000 zł
    uslugi_rejestr_vat.powrot_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-08-15", wartosc="4000,00"
    )
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).pozostalo == Decimal("11000.00")
    assert vat_dane.zbierz(conn, "2027-08").pozycje == {("CO", "DE", "987654321", 2): 1}
    zdarzenie = conn.execute("SELECT id FROM rejestr_vat_call_off_zdarzenie").fetchone()[0]

    uslugi_rejestr_vat.anuluj_zdarzenie_call_off(
        conn, kontekst=_kontekst(), zdarzenie_id=zdarzenie, powod="zła kwota powrotu"
    )

    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).pozostalo == Decimal("15000.00")
    assert vat_dane.zbierz(conn, "2027-08").pozycje == {}


def test_cli_przemieszczenie_anuluj_zdejmuje_wpis_i_odmawia_drugi_raz(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat"]
    assert main(argumenty + ["przemieszczenie", "--rodzaj", "wdt", "--data", "2027-03-15", "--kraj", "DE",
                             "--nr-vat-ue", "DE123456789", "--wartosc", "20000,00"]) == 0
    capsys.readouterr()

    assert main(argumenty + ["przemieszczenie-anuluj", "--numer", "WEW/2027/0001", "--powod", "pomyłka"]) == 0
    assert main(argumenty + ["przemieszczenie-anuluj", "--numer", "WEW/2027/0001", "--powod", "pomyłka"]) == 1
    assert "został już anulowany" in capsys.readouterr().out
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT anulowany_powod FROM rejestr_vat_przemieszczenie").fetchone() == ("pomyłka",)
    finally:
        conn.close()


def test_cli_call_off_anuluj_zdejmuje_wysylke_z_listy(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--opis", "pompy hydrauliczne",
                             "--ilosc", "120 sztuk"]) == 0
    capsys.readouterr()

    assert main(argumenty + ["anuluj", "--id", "1", "--powod", "zły nabywca"]) == 0
    assert main(argumenty + ["lista"]) == 0
    assert "Brak otwartych wysyłek call-off." in capsys.readouterr().out


# --- Wyłączenie z art. 13 ust. 4: opis, powrót i ustanie (uwagi R006#6 i R006#7) ----------

# Liczby policzone ręcznie: pompa 5 000,00 zł (K_21 = 5 000,00 zł przy WDT z ustania), wyjazd 10.02.2027,
# ustanie 10.03.2027 (obowiązek w dniu ustania, okres 2027-03). Zwykły WDT z 10.03 dałby okres 2027-04.


def _wylaczenie(cfg, conn, *, data="2027-02-10", punkt="6", wartosc="5000,00", data_powrotu="",
                opis="Pompa hydrauliczna", ilosc="1 szt."):
    return uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        rodzaj="wylaczenie",
        data=data,
        kraj="DE",
        wartosc=wartosc,
        punkt=punkt,
        data_powrotu=data_powrotu,
        opis=opis,
        ilosc=ilosc,
    )


def test_wylaczenie_bez_opisu_albo_ilosci_to_odmowa_bez_zapisu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError, match="opisu towaru i jego ilości"):
        _wylaczenie(cfg, conn, opis="  ")
    with pytest.raises(NieprawidloweDaneError, match="opisu towaru i jego ilości"):
        _wylaczenie(cfg, conn, ilosc="")
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_ustanie_wylaczenia_to_wdt_z_obowiazkiem_w_dniu_ustania(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn)
    komunikat = uslugi_rejestr_vat.ustanie_wylaczenia(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-03-10", nr_vat_ue="DE123456789"
    )
    assert komunikat == "Ustanie wyłączenia WEW/2027/0001: WDT WEW/2027/0002 z dnia 2027-03-10, okres 2027-03."
    assert conn.execute(
        "SELECT rodzaj, okres, podstawa, wylaczenie_id, k_21 FROM rejestr_vat_przemieszczenie ORDER BY id"
    ).fetchall() == [
        ("wylaczenie", "2027-02", "art. 13 ust. 4 pkt 6", None, None),
        ("wdt", "2027-03", "art. 13 ust. 5", 1, "5000.00"),
    ]
    _dowod(conn, "WEW/2027/0002", "2027-04-10")
    assert dane.zbierz(conn, "2027-03").k_21 == Decimal("5000.00")
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("0")
    assert uslugi_rejestr_vat.otwarte_wylaczenia(conn) == "Brak otwartych wyłączeń z art. 13 ust. 4."


def test_ustanie_po_powrocie_i_drugie_ustanie_to_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn, data_powrotu="2027-02-20")
    with pytest.raises(NieprawidloweDaneError, match="ma już powrót"):
        uslugi_rejestr_vat.ustanie_wylaczenia(
            cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-03-10", nr_vat_ue="DE123456789"
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 1

    _wylaczenie(cfg, conn, data="2027-03-01")
    uslugi_rejestr_vat.ustanie_wylaczenia(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0002", na_dzien="2027-03-10", nr_vat_ue="DE123456789"
    )
    with pytest.raises(NieprawidloweDaneError, match="już zakończone"):
        uslugi_rejestr_vat.ustanie_wylaczenia(
            cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0002", na_dzien="2027-03-11", nr_vat_ue="DE123456789"
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 3


def test_ustanie_pkt_8_po_24_miesiacach_to_odmowa_a_w_terminie_przechodzi(cfg_i_baza):
    """Pkt 8 z wyjazdem 2.05.2026 trwa najwyżej do 2.05.2028. Ustanie 3.05.2028 to odmowa, 2.05.2028
    (ostatni dzień terminu) to WDT z okresem 2028-05 i kwotą 3 000,00 zł."""
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn, data="2026-05-02", punkt="8", wartosc="3000,00")
    with pytest.raises(NieprawidloweDaneError, match="24 miesiące, do 2028-05-02"):
        uslugi_rejestr_vat.ustanie_wylaczenia(
            cfg, conn, kontekst=_kontekst(), dowod="WEW/2026/0001", na_dzien="2028-05-03", nr_vat_ue="DE123456789"
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 1

    uslugi_rejestr_vat.ustanie_wylaczenia(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2026/0001", na_dzien="2028-05-02", nr_vat_ue="DE123456789"
    )
    assert conn.execute(
        "SELECT okres, k_21 FROM rejestr_vat_przemieszczenie WHERE rodzaj = 'wdt'"
    ).fetchall() == [("2028-05", "3000.00")]


def test_powrot_wpisany_pozniej_zamyka_pozycje_na_liscie(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn, data="2027-03-01")
    assert uslugi_rejestr_vat.otwarte_wylaczenia(conn) == (
        "WEW/2027/0001  wyjazd 2027-03-01  DE  5000.00 PLN  pkt 6  opis: Pompa hydrauliczna  ilość: 1 szt."
    )
    with pytest.raises(NieprawidloweDaneError, match="nie może być wcześniejsza"):
        uslugi_rejestr_vat.zamknij_wylaczenie(
            conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-02-28"
        )

    komunikat = uslugi_rejestr_vat.zamknij_wylaczenie(
        conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-03-20"
    )
    assert komunikat == "Zapisano powrót towaru z wyłączenia WEW/2027/0001 z dnia 2027-03-20."
    assert conn.execute("SELECT data_powrotu FROM rejestr_vat_przemieszczenie").fetchone() == ("2027-03-20",)
    assert uslugi_rejestr_vat.otwarte_wylaczenia(conn) == "Brak otwartych wyłączeń z art. 13 ust. 4."
    with pytest.raises(NieprawidloweDaneError, match="ma już powrót"):
        uslugi_rejestr_vat.zamknij_wylaczenie(
            conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-03-25"
        )


def test_wylaczenie_z_zywym_ustaniem_nie_anuluje_sie_bez_wdt(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn)
    uslugi_rejestr_vat.ustanie_wylaczenia(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-03-10", nr_vat_ue="DE123456789"
    )
    with pytest.raises(NieprawidloweDaneError, match="Najpierw anuluj ten WDT"):
        uslugi_rejestr_vat.anuluj_przemieszczenie(
            cfg,
            conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka"
        )

    uslugi_rejestr_vat.anuluj_przemieszczenie(cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0002", powod="pomyłka")
    assert uslugi_rejestr_vat.otwarte_wylaczenia(conn).startswith("WEW/2027/0001  wyjazd 2027-02-10")
    assert dane.zbierz(conn, "2027-03").k_21 == Decimal("0")


def test_cli_wylaczenie_opis_powrot_ustanie_i_lista(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat"]
    assert main(argumenty + ["przemieszczenie", "--rodzaj", "wylaczenie", "--data", "2027-02-10", "--kraj", "DE",
                             "--wartosc", "5000,00", "--punkt", "6", "--opis", "Pompa hydrauliczna",
                             "--ilosc", "1 szt."]) == 0
    assert main(argumenty + ["przemieszczenie", "--rodzaj", "wylaczenie", "--data", "2027-02-11", "--kraj", "DE",
                             "--wartosc", "900,00", "--punkt", "7"]) == 1
    capsys.readouterr()

    assert main(argumenty + ["wylaczenie", "otwarte"]) == 0
    assert "WEW/2027/0001  wyjazd 2027-02-10  DE  5000.00 PLN  pkt 6" in capsys.readouterr().out
    assert main(argumenty + ["wylaczenie", "powrot", "--dowod", "WEW/2027/0001", "--data", "2027-02-20"]) == 0
    assert main(argumenty + ["wylaczenie", "ustanie", "--dowod", "WEW/2027/0001", "--data", "2027-03-10",
                             "--nr-vat-ue", "DE123456789"]) == 1
    assert "ma już powrót" in capsys.readouterr().out


# --- Ewidencja call-off: adres magazynu, opis i ilość (uwaga R006#11) ----------------------


def test_wysylka_call_off_bez_adresu_opisu_albo_ilosci_to_odmowa_bez_zapisu(tmp_path):
    """Ewidencja z art. 109 ust. 11c odsyła do art. 54a ust. 1 rozporządzenia 282/2011: adres magazynu, opis
    i ilość towaru. Brak którejkolwiek to odmowa bez wiersza i bez wartości domyślnej."""
    cfg, conn = _baza_z_profilem_vat(tmp_path, "czynny")
    try:
        for brak in ("adres_magazynu", "opis", "ilosc"):
            with pytest.raises(NieprawidloweDaneError, match="wymaga adresu magazynu, opisu i ilości towaru"):
                _wysylka(cfg, conn, **{brak: ""})
        assert _liczba(conn, "rejestr_vat_call_off") == 0
    finally:
        conn.close()


def test_wysylka_call_off_zapisuje_adres_opis_i_ilosc(tmp_path):
    """Wysyłka 15 000,00 zł z adresem, opisem i ilością zapisuje się w wierszu; kwota zostaje 15000.00."""
    cfg, conn = _baza_z_profilem_vat(tmp_path, "czynny")
    try:
        id_wysylki = _wysylka(cfg, conn)
        wiersz = conn.execute(
            "SELECT adres_magazynu, opis, ilosc, wartosc FROM rejestr_vat_call_off WHERE id = ?", (id_wysylki,)
        ).fetchone()
        assert tuple(wiersz) == ("Lagerstrasse 1, 10115 Berlin", "pompy hydrauliczne", "120 sztuk", "15000.00")
    finally:
        conn.close()


def test_cli_call_off_dodaj_bez_opisu_to_odmowa(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--ilosc", "120 sztuk"]) == 1
    assert "wymaga adresu magazynu, opisu i ilości towaru" in capsys.readouterr().out


# --- R146#3: testy CLI sprawdzają wiersze w bazie, a nie tylko początek wydruku -------------------


def _dodaj_wysylke_cli(argumenty: list[str]) -> None:
    assert main(argumenty + ["dodaj", "--nabywca", "Muster GmbH", "--nr-vat-nabywcy", "DE987654321",
                             "--nr-vat-wlasny", "DE123456789", "--data-wysylki", "2027-01-10",
                             "--data-wprowadzenia", "2027-01-10", "--wartosc", "15000,00",
                             "--adres-magazynu", "Lagerstrasse 1, 10115 Berlin", "--opis", "pompy hydrauliczne",
                             "--ilosc", "120 sztuk"]) == 0


def test_cli_przejecie_z_wartoscia_zapisuje_czesc_wysylki(repo):
    """Przejęcie 6 000,00 zł z wysyłki 15 000,00 zł: zdarzenie niesie 6000.00, a nie całą wartość.
    Liczba policzona ręcznie: 6 000,00 zł to część wartości, więc 15 000,00 − 6 000,00 = 9 000,00 zł zostaje."""
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    _dodaj_wysylke_cli(argumenty)
    assert main(argumenty + ["przejecie", "--id", "1", "--data", "2027-06-30", "--wartosc", "6000,00"]) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        zdarzenia = conn.execute(
            "SELECT rodzaj, wartosc FROM rejestr_vat_call_off_zdarzenie WHERE call_off_id = 1"
        ).fetchall()
        assert [(z[0], Decimal(z[1])) for z in zdarzenia] == [("przejecie", Decimal("6000.00"))]
    finally:
        conn.close()


def test_cli_call_off_ustanie_z_wartoscia_daje_wdt_za_czesc(repo):
    """Ustanie 1 000,00 zł z wysyłki 15 000,00 zł daje WDT z art. 13 ust. 3 na 1 000,00 zł, a nie na całość.
    Reszta 14 000,00 zł zostaje w wysyłce: drugie ustanie na 14 000,00 zł przechodzi i zamyka wysyłkę,
    a kolejne na 1,00 zł to odmowa, bo nic już nie zostało."""
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat", "call-off"]
    _dodaj_wysylke_cli(argumenty)
    assert main(argumenty + ["ustanie", "--id", "1", "--data", "2027-06-30", "--wartosc", "1000,00",
                             "--powod", "zbycie"]) == 0
    assert main(argumenty + ["ustanie", "--id", "1", "--data", "2027-06-30", "--wartosc", "14000,00",
                             "--powod", "zbycie"]) == 0
    assert main(argumenty + ["ustanie", "--id", "1", "--data", "2027-06-30", "--wartosc", "1,00",
                             "--powod", "zbycie"]) == 1
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wdt = conn.execute(
            "SELECT k_21 FROM rejestr_vat_przemieszczenie WHERE rodzaj = 'wdt' AND call_off_id = 1 ORDER BY id"
        ).fetchall()
        assert [Decimal(w[0]) for w in wdt] == [Decimal("1000.00"), Decimal("14000.00")]
    finally:
        conn.close()


def test_cli_wnt_pelne_zapisuje_k_23_k_24_k_42_k_43(repo):
    """WNT 10 000,00 zł przy stawce 23 % i pełnym prawie do odliczenia: K_23 = 10 000,00, K_24 = 2 300,00,
    K_42 = 10 000,00, K_43 = 2 300,00. Liczba ręczna: 10 000 × 23 % = 2 300. Okres 2027-05: obowiązek 15.05.2027."""
    _profil_vat_w_repo(repo)
    assert main(["--config", str(repo / "config.toml"), "rejestr-vat", "przemieszczenie", "--rodzaj", "wnt",
                 "--data", "2027-04-20", "--kraj", "DE", "--nr-vat-ue", "DE123456789", "--wartosc", "10000,00",
                 "--stawka", "23", "--odliczenie", "tak"]) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = tuple(conn.execute(
            "SELECT rodzaj, okres, k_21, k_23, k_24, k_42, k_43 FROM rejestr_vat_przemieszczenie"
        ).fetchone())
    finally:
        conn.close()
    assert wiersz[:2] == ("wnt", "2027-05")
    assert wiersz[2] is None
    assert [Decimal(v) for v in wiersz[3:]] == [
        Decimal("10000.00"), Decimal("2300.00"), Decimal("10000.00"), Decimal("2300.00")
    ]


def test_cli_wylaczenie_zapisuje_wiersz_bez_kwot_i_bez_vat_ue(repo):
    """Naprawa z art. 13 ust. 4 pkt 6 to wiersz WEW bez K_xx i bez numeru VAT UE, z okresem miesiąca ruchu 2027-02.
    Kwota 5 000,00 zł zostaje tylko w wartości i nie wchodzi do żadnej kolumny JPK."""
    _profil_vat_w_repo(repo)
    assert main(["--config", str(repo / "config.toml"), "rejestr-vat", "przemieszczenie", "--rodzaj", "wylaczenie",
                 "--data", "2027-02-10", "--kraj", "DE", "--wartosc", "5000,00", "--punkt", "6",
                 "--opis", "Pompa hydrauliczna", "--ilosc", "1 szt."]) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = tuple(conn.execute(
            "SELECT rodzaj, okres, nr_vat_ue, k_21, k_23, k_24, k_42, k_43, wartosc FROM rejestr_vat_przemieszczenie"
        ).fetchone())
    finally:
        conn.close()
    assert wiersz == ("wylaczenie", "2027-02", None, None, None, None, None, None, "5000.00")


# --- WDT z przemieszczenia bez dowodu wywozu: art. 42 ust. 12 i 12a (uwaga R006#5) -------------------------
# Liczby policzone RĘCZNIE: WDT 20 000,00 zł z 15.03.2027, obowiązek 15.04.2027, okres 2027-04. Termin deklaracji
# za kwiecień: 25.05.2027 (wtorek). Termin za czerwiec: 25.07.2027 to niedziela, więc 26.07.2027 (poniedziałek).
# Stawka krajowa 23 %: 20 000,00 × 23 % = 4 600,00 zł. Miesięczny okres stawki krajowej to kolejny po następnym,
# czyli 2027-06 (art. 42 ust. 12 pkt 2). Kwartalny: II kwartał 2027, okres stawki krajowej to III kwartał, 2027-09.


def test_wdt_bez_dowodu_w_terminie_wypada_z_kwietnia_z_ostrzezeniem_i_nie_blokuje_plikow(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    jpk = dane.zbierz(conn, "2027-04")
    assert (jpk.k_21, len(jpk.sprzedaz)) == (Decimal("0"), 0)
    assert jpk.odmowy_pozycji == ()
    assert len(jpk.uwagi_pozycji) == 1
    assert "WEW/2027/0001" in jpk.uwagi_pozycji[0]
    assert "brak dowodu wywozu" in jpk.uwagi_pozycji[0]
    assert "za 2027-06" in jpk.uwagi_pozycji[0]
    assert any("WEW/2027/0001" in o for o in vat_dane.zbierz(conn, "2027-04").ostrzezenia)


def test_stawka_krajowa_23_procent_idzie_do_k19_k20_w_czerwcu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23")
    jpk = dane.zbierz(conn, "2027-06")
    assert (jpk.k_19, jpk.k_20, jpk.k_21) == (Decimal("20000.00"), Decimal("4600.00"), Decimal("0"))
    assert [(w.dowod_sprzedazy, w.typ_dokumentu, dict(w.kwoty)) for w in jpk.sprzedaz] == [
        ("WEW/2027/0001", "WEW", {"k_19": Decimal("20000.00"), "k_20": Decimal("4600.00")})
    ]
    # W kwietniu dostawy już nie ma, a za czerwiec VAT-UE nie wykazuje stawki krajowej.
    assert dane.zbierz(conn, "2027-04").k_19 == Decimal("0")
    assert vat_dane.zbierz(conn, "2027-06").pozycje == {}


def test_dowod_przed_terminem_kwietnia_zostaje_w_kwietniu_bez_stawki_w_czerwcu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    _dowod(conn)  # 10.05.2027, przed terminem deklaracji za kwiecień
    jpk = dane.zbierz(conn, "2027-04")
    assert jpk.k_21 == Decimal("20000.00")
    assert jpk.odmowy_pozycji == ()
    assert dane.zbierz(conn, "2027-06").k_19 == Decimal("0")


def test_dowod_po_terminie_kwietnia_wraca_korekta_do_kwietnia_12a(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    _dowod(conn, data="2027-06-10")  # po 25.05.2027, przed 26.07.2027
    jpk = dane.zbierz(conn, "2027-04")
    assert jpk.k_21 == Decimal("20000.00")
    assert any("art. 42 ust. 12a" in o and "WEW/2027/0001" in o for o in jpk.uwagi_pozycji)
    assert jpk.odmowy_pozycji == ()
    assert dane.zbierz(conn, "2027-06").odmowy_pozycji == ()
    assert dane.zbierz(conn, "2027-06").uwagi_pozycji == ()
    assert dane.zbierz(conn, "2027-06").k_19 == Decimal("0")


def test_dowod_po_terminie_czerwca_wypada_ze_stawka_krajowa_i_wymaga_korekty(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23")
    assert dane.zbierz(conn, "2027-06").k_19 == Decimal("20000.00")
    _dowod(conn, data="2027-08-02")  # po 26.07.2027, czyli po terminie deklaracji za czerwiec
    jpk_czerwiec = dane.zbierz(conn, "2027-06")
    assert (jpk_czerwiec.k_19, jpk_czerwiec.k_20) == (Decimal("0"), Decimal("0"))
    assert any("wypada z 2027-06" in o for o in jpk_czerwiec.uwagi_pozycji)
    assert jpk_czerwiec.odmowy_pozycji == ()
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("20000.00")


def test_kwartalny_bez_dowodu_wchodzi_w_trzeci_kwartal_ze_stawka(cfg_i_baza_kwartalny):
    cfg, conn = cfg_i_baza_kwartalny
    _wdt(cfg, conn)
    jpk = dane.zbierz(conn, "2027-04", z_nadwyzka=False)
    assert jpk.k_21 == Decimal("0")
    assert jpk.odmowy_pozycji == ()
    assert any("za 2027-09" in o for o in jpk.uwagi_pozycji)
    bez_stawki = dane.zbierz(conn, "2027-09", z_nadwyzka=False)
    assert any("przemieszczenie-stawka --numer WEW/2027/0001" in o for o in bez_stawki.odmowy_pozycji)
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23")
    trzeci = dane.zbierz(conn, "2027-09", z_nadwyzka=False)
    assert (trzeci.k_19, trzeci.k_20) == (Decimal("20000.00"), Decimal("4600.00"))
    assert dane.zbierz(conn, "2027-06", z_nadwyzka=False).k_19 == Decimal("0")


def test_vat_ue_pomija_wdt_bez_stawki_z_ostrzezeniem_a_jpk_odmawia(cfg_i_baza):
    # Liczby policzone RĘCZNIE. A: WDT 20 000,00 zł z 15.03.2027, obowiązek 15.04.2027, bez dowodu, więc stawka krajowa
    # za 2027-06 (art. 42 ust. 12 pkt 2 ustawy o VAT). B: WDT 5 000,00 zł z 15.05.2027, obowiązek 15.06.2027, dowód
    # 20.07.2027, przed terminem za czerwiec (26.07.2027), więc 0 % w 2027-06. Za czerwiec JPK odmawia (A bez stawki),
    # a VAT-UE powstaje z samym B: 5 000 zł, grupa 1, DE 123456789, bez A. A wypada z ostrzeżeniem z numerem WEW/2027/0001.
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    wdt_b = _wdt(cfg, conn, data="2027-05-15", wartosc="5000,00")
    _dowod(conn, numer=wdt_b.dowod, data="2027-07-20")

    czerwiec = dane.zbierz(conn, "2027-06")
    assert any("przemieszczenie-stawka --numer WEW/2027/0001" in o for o in czerwiec.odmowy_pozycji)

    stan = vat_dane.zbierz(conn, "2027-06")
    assert stan.pozycje == {("WDT", "DE", "123456789", 1): 5000}
    assert stan.wykluczone == ()
    assert len(stan.ostrzezenia) == 1
    assert "WEW/2027/0001" in stan.ostrzezenia[0]
    assert "20000" in stan.ostrzezenia[0]

    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-06", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Dc>5000</P_Dc>" in xml
    assert b"<P_Dc>20000</P_Dc>" not in xml
    assert wynik.ostrzezenia == stan.ostrzezenia


def _korekty_ewidencji_skrzynki(conn, dzisiaj):
    """Pozycje korekt ewidencji WDT kwartalnika w skrzynce wywozu; pozycje faktur są tu bez znaczenia."""
    return [
        p for p in uslugi_skrzynka._pozycje_wywozu(conn, dzisiaj)
        if p.identyfikator.startswith("korekta-ewidencji-wdt:")
    ]


def test_wew_dowod_po_terminie_stawki_krajowej_daje_dwie_korekty_jak_faktura(cfg_i_baza):
    # SA3: WEW jak faktura. Przemieszczenie 20 000 zł z 15.02.2027 (obowiązek 15.03.2027, art. 20 ust. 1), dowód 1.07.2027. Termin za marzec to
    # 26.04.2027 (25.04 to niedziela), więc 0 % w marcu wraca korektą (art. 42 ust. 12a). Termin za maj to 25.06.2027, więc
    # w maju dostawa była ze stawką krajową, a korekta maja ją usuwa (art. 42 ust. 12 pkt 2). Oczekiwane: dwie pozycje,
    # marzec i maj, z poleceniem korekty każdego okresu.
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2027-02-15")
    _dowod(conn, data="2027-07-01")
    korekty = [
        p
        for p in rv_nabycie.brakujace_wywozu_przemieszczen(conn, date(2027, 7, 2))
        if p.numer_przemieszczenia == "WEW/2027/0001" and p.rodzaj_pozycji == "korekta"
    ]
    # Marzec to okres powstania obowiązku: korekta JPK idzie razem z VAT-UE. Maj to okres stawki krajowej, bez VAT-UE.
    assert [p.naprawa for p in korekty] == [
        "złóż korektę JPK za 2027-03; złóż VAT-UE za 2027-03, a jeśli była już złożona, korektę VAT-UEK za 2027-03",
        "złóż korektę JPK za 2027-05",
    ]
    # Skrzynka rozróżnia obie korekty: wspólny identyfikator zlałby je w jedną pozycję.
    identyfikatory = [
        p.identyfikator
        for p in uslugi_skrzynka._pozycje_wywozu(conn, date(2027, 7, 2))
        if p.identyfikator.startswith("wywoz:WEW/2027/0001:korekta")
    ]
    assert identyfikatory == ["wywoz:WEW/2027/0001:korekta", "wywoz:WEW/2027/0001:korekta:2027-05"]


def _zloz_w_dniu(conn, rodzaj: str, okres: str, zlozono: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, ?, 'przyjete', 'recznie')",
        (rodzaj, okres, zlozono),
    )
    conn.commit()


def _zloz_vat_ue_w_dniu(conn, okres: str, zlozono: str) -> None:
    """VAT-UE odnotowana ręcznie z informacją powiązaną ze złożeniem, jak po wysyłce programu."""
    cur = conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'VAT-UE', ?, ?, 'przyjete', 'recznie')",
        (okres, zlozono),
    )
    conn.execute(
        "INSERT INTO vat_ue_informacja (okres, rodzaj, sciezka_xml, sha256, zlozenie_id) "
        "VALUES (?, 'VAT-UE', 'reczna.xml', ?, ?)",
        (okres, "0" * 64, cur.lastrowid),
    )
    conn.commit()


def _korekty_wywozu_przemieszczenia(conn, dzisiaj: date) -> list[str]:
    return [
        p.identyfikator
        for p in uslugi_skrzynka._pozycje_wywozu(conn, dzisiaj)
        if p.identyfikator.startswith("wywoz:WEW/2027/0001:korekta")
    ]


def test_korekta_wywozu_przemieszczenia_znika_po_zlozeniu_po_wpisie_dowodu(cfg_i_baza):
    # WDT 20 000 zł z 15.02.2027 bez dowodu w terminie. Dowód 1.07.2027 przyszedł po terminach marca i maja, więc są dwie
    # korekty: marzec (JPK i VAT-UE, bo to okres powstania obowiązku) i maj (sama stawka krajowa, JPK). Złożenia z 2000 r.
    # są przed wpisem dowodu (wpis to dziś), z 2099 r. po nim. Filtr złożeń działa w skrzynce, a `brakujace_wywozu_przemieszczen`
    # zwraca obie korekty przez cały czas.
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2027-02-15")
    _dowod(conn, data="2027-07-01")
    dzisiaj = date(2027, 7, 2)
    wszystkie = "wywoz:WEW/2027/0001:korekta", "wywoz:WEW/2027/0001:korekta:2027-05"

    _zloz_w_dniu(conn, "JPK_V7M", "2027-05", "2000-01-10")
    assert _korekty_wywozu_przemieszczenia(conn, dzisiaj) == list(wszystkie)

    _zloz_w_dniu(conn, "JPK_V7M", "2027-05", "2099-06-10")
    assert _korekty_wywozu_przemieszczenia(conn, dzisiaj) == ["wywoz:WEW/2027/0001:korekta"]

    _zloz_w_dniu(conn, "JPK_V7M", "2027-03", "2099-06-10")
    assert _korekty_wywozu_przemieszczenia(conn, dzisiaj) == ["wywoz:WEW/2027/0001:korekta"]

    _zloz_vat_ue_w_dniu(conn, "2027-03", "2099-06-10")
    assert _korekty_wywozu_przemieszczenia(conn, dzisiaj) == []
    korekty = [
        p for p in rv_nabycie.brakujace_wywozu_przemieszczen(conn, dzisiaj)
        if p.numer_przemieszczenia == "WEW/2027/0001" and p.rodzaj_pozycji == "korekta"
    ]
    assert len(korekty) == 2


def test_vat_ue_wew_bez_dowodu_radzi_tylko_dowod_nie_stawke(cfg_i_baza):
    # SA4: komunikat VAT-UE o WEW bez dowodu ma radzić dowód. Stawka krajowa nie wchodzi do VAT-UE (art. 100 ust. 1 pkt 1
    # ustawy o VAT), więc nie może być radą w tym zdaniu. Przemieszczenie 20 000 zł z 15.03.2027 bez dowodu, miesięcznie: obowiązek 15.04.2027 (art. 20 ust. 1), więc okres 2027-04.
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    wykluczone = vat_dane.zbierz(conn, "2027-04").wykluczone
    zdanie = next(z for z in wykluczone if "WEW/2027/0001" in z)
    assert "rejestr-vat przemieszczenie-dowod" in zdanie
    assert "przemieszczenie-stawka" not in zdanie
    assert "albo stawkę" not in zdanie


def test_vat_ue_wew_bez_stawki_krajowej_nie_radzi_wpisu_stawki(cfg_i_baza):
    # SA4: WDT z przemieszczenia z 15.12.2026 (obowiązek 15.01.2027, art. 20 ust. 1) bez dowodu wchodzi ze stawką krajową za marzec. Brak stawki nie odmawia VAT-UE,
    # tylko zostawia uwagę w ostrzeżeniach. Uwaga mówi, że VAT-UE stawki nie niesie, a nie każe jej wpisywać.
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2026-12-15", wartosc="20000,00")
    ostrzezenia = vat_dane.zbierz(conn, "2027-03").ostrzezenia
    zdanie = next(o for o in ostrzezenia if "WEW/2026/0001" in o)
    assert "nie wchodzi do informacji VAT-UE za 2027-03" in zdanie
    assert "Wpisz" not in zdanie
    assert "przemieszczenie-stawka" not in zdanie


def _wystapienia_wew_w_roku(conn, rok: int, numer: str) -> list[tuple[str, dict[str, Decimal]]]:
    """Okresy roku, w których `wywoz_przemieszczen_do_okresu` (JPK i VAT-UE) wykazuje WDT z przemieszczenia, z kwotami K."""
    wynik: list[tuple[str, dict[str, Decimal]]] = []
    for miesiac in range(1, 13):
        okres = f"{rok}-{miesiac:02d}"
        wiersze, _odmowy = rv_nabycie.wywoz_przemieszczen_do_okresu(conn, okres)
        wynik.extend((okres, kwoty) for w, kwoty in wiersze if w["dowod_sprzedazy"] == numer)
    return wynik


def _zmiana_profilu_od(conn, czestotliwosc: str, od: date, podstawa_przejscia: str | None = None) -> None:
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk=czestotliwosc,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        podstawa_przejscia=podstawa_przejscia,
    )


def test_wew_ze_stycznia_bez_dowodu_kwartalny_wchodzi_raz_w_czerwcu(cfg_i_baza):
    # SA2 dla WEW, ta sama reguła co dla faktury. Przemieszczenie WDT 20 000 zł z 15.01.2027 bez dowodu, stawka 23 %.
    # Obowiązek 15.02.2027 (art. 20 ust. 1) leży w kwartale I (kwartalny od 1.01.2027), więc stawka krajowa idzie za czerwiec 2027.
    # Dobrowolny powrót (art. 99 ust. 4) wchodzi dopiero po 4 kwartałach z deklaracjami kwartalnymi, czyli od 1.01.2028,
    # więc 1.04.2027 wymaga podstawy obowiązkowej (ust. 3c–3e albo 5). Scena podaje art. 99 ust. 5 (limit sprzedaży):
    # program podstawy nie weryfikuje, a test wymaga, żeby czerwiec był miesięczny.
    # Kwoty: 23 % z 20 000 zł = 4 600 zł (liczone ręcznie). Bez poprawki JPK za czerwiec (miesięczny) nie widziałby
    # wiersza z obowiązku według metody kwartalnej, więc dostawa nie wchodziłaby wcale.
    cfg, conn = cfg_i_baza
    _zmiana_profilu_od(conn, "kwartalna", date(2027, 1, 1))
    _zmiana_profilu_od(conn, "miesieczna", date(2027, 4, 1), podstawa_przejscia="limit_sprzedazy")
    _wdt(cfg, conn, data="2027-01-15", wartosc="20000,00")
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23"
    )
    assert _wystapienia_wew_w_roku(conn, 2027, "WEW/2027/0001") == [
        ("2027-06", {"k_19": Decimal("20000.00"), "k_20": Decimal("4600.00")})
    ]


def test_wew_miesieczny_wchodzi_raz_w_marcu_przed_kwartalnym(cfg_i_baza):
    # SA2 dla WEW, druga strona: WDT 15.12.2026, obowiązek 15.01.2027 w profilu miesięcznym (otwartym od 2026),
    # kwartalny od 1.04.2027. Miesięczna metoda z okresu obowiązku wykazuje stawkę krajową za marzec, a kwartalna od
    # kwietnia nie wpisuje jej drugi raz.
    # Kwoty: 4 600 zł (23 % z 20 000 zł, liczone ręcznie).
    cfg, conn = cfg_i_baza
    _zmiana_profilu_od(conn, "kwartalna", date(2027, 4, 1))
    _wdt(cfg, conn, data="2026-12-15", wartosc="20000,00")
    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=_kontekst(), numer="WEW/2026/0001", stawka_vat="23"
    )
    assert _wystapienia_wew_w_roku(conn, 2027, "WEW/2026/0001") == [
        ("2027-03", {"k_19": Decimal("20000.00"), "k_20": Decimal("4600.00")})
    ]


def test_kwartalny_dowod_po_ewidencji_daje_korekte_w_uwadze_i_w_skrzynce(cfg_i_baza_kwartalny):
    """Kwartalnik. WDT 20 000,00 zł z 15.03.2027, obowiązek 15.04.2027. Ewidencja za kwiecień poszła 25.05.2027 bez
    dowodu. Dowód 10.06.2027 jest po tym terminie, a przed terminem deklaracji za II kwartał (25.07.2027), więc 0 %
    idzie korektą ewidencji za 2027-04 (art. 42 ust. 12a). Uwaga i pozycja skrzynki podają ją z kwotą 20000.00 zł."""
    cfg, conn = cfg_i_baza_kwartalny
    _wdt(cfg, conn)
    _dowod(conn, data="2027-06-10")

    jpk = dane.zbierz(conn, "2027-04", z_nadwyzka=False)
    assert any("WEW/2027/0001" in o and "korektą JPK_V7K za 2027-04" in o for o in jpk.uwagi_pozycji)
    pozycje = _korekty_ewidencji_skrzynki(conn, date(2027, 6, 11))
    assert [(p.identyfikator, p.tytul) for p in pozycje] == [
        ("korekta-ewidencji-wdt:2027-04:WEW/2027/0001", "Korekta ewidencji JPK_V7K za 2027-04: WEW/2027/0001")
    ]
    assert "20000.00 zł" in pozycje[0].zdanie


def test_korekta_ewidencji_znika_dopiero_po_zlozeniu_jpk_v7k_za_jej_miesiac(cfg_i_baza_kwartalny):
    """Ta sama dostawa co wyżej, dowód 10.06.2027. Plik za maj złożony 20.06.2027 niesie ewidencję maja, więc korekta
    kwietnia zostaje w skrzynce. Znika po złożeniu JPK_V7K za kwiecień."""
    cfg, conn = cfg_i_baza_kwartalny
    _wdt(cfg, conn)
    _dowod(conn, data="2027-06-10")
    assert len(_korekty_ewidencji_skrzynki(conn, date(2027, 6, 11))) == 1
    # Złożenie liczy się od dnia wpisu dowodu (dziennik), a nie od zegara bazy: wpis ustawiam na dzień dowodu.
    conn.execute(
        "UPDATE dziennik_zdarzen SET ts = '2027-06-10T09:00:00.000Z' "
        "WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'"
    )
    conn.commit()

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-06-20", okres="2027-05")
    assert len(_korekty_ewidencji_skrzynki(conn, date(2027, 6, 21))) == 1

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-06-22", okres="2027-04")
    assert _korekty_ewidencji_skrzynki(conn, date(2027, 6, 23)) == []


def test_korekta_ewidencji_porownuje_zlozenie_z_dniem_wpisu_dowodu_nie_z_datą_otrzymania(cfg_i_baza_kwartalny):
    """SB3: dowód z 27.02.2027, plik za styczeń wysłany 28.02, a dowód wpisany do programu 1.03.2027 (dziennik
    `rejestr_vat.przemieszczenie.dowod`). Plik z 28.02 jeszcze nie niesie 0 % dla tej dostawy, więc korekta zostaje.
    Znika dopiero po złożeniu po wpisie (2.03). W dzienniku chwila zapisu to 1.03.2027 10:00 czasu polskiego, czyli
    09:00 UTC; w teście ustawiam ją jawnie, bo zwykły zapis dziennika bierze zegar bazy."""
    cfg, conn = cfg_i_baza_kwartalny
    # Obowiązek 15.01.2027 (art. 20 ust. 1): okres styczeń, nie luty. Numer WEW nosi rok dokumentu: WEW/2026/0001.
    _wdt(cfg, conn, data="2026-12-15", wartosc="20000,00")
    _dowod(conn, "WEW/2026/0001", "2027-02-27")
    conn.execute(
        "UPDATE dziennik_zdarzen SET ts = '2027-03-01T09:00:00.000Z' "
        "WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'"
    )
    conn.commit()
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-02-28", okres="2027-01")
    assert len(_korekty_ewidencji_skrzynki(conn, date(2027, 3, 2))) == 1

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-03-02", okres="2027-01")
    assert _korekty_ewidencji_skrzynki(conn, date(2027, 3, 3)) == []


def test_korekta_ewidencji_wyslana_z_programu_w_dniu_wpisu_dowodu_liczy_sie_od_chwili(cfg_i_baza_kwartalny):
    """Dowód wpisany 1.03.2027 o 09:00 UTC. Plik wysłany z programu tego dnia o 08:00 dowodu nie niesie, więc pozycja
    zostaje; plik z 10:00 już go niesie, więc pozycja znika."""
    cfg, conn = cfg_i_baza_kwartalny
    # Obowiązek 15.01.2027 (art. 20 ust. 1): okres styczeń, nie luty. Numer WEW nosi rok dokumentu: WEW/2026/0001.
    _wdt(cfg, conn, data="2026-12-15", wartosc="20000,00")
    _dowod(conn, "WEW/2026/0001", "2027-02-27")
    conn.execute(
        "UPDATE dziennik_zdarzen SET ts = '2027-03-01T09:00:00.000Z' "
        "WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'"
    )
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2027-01', 0, 'v7k.xml')"
    )
    for chwila, zostaje in (("2027-03-01T08:00:00Z", 1), ("2027-03-01T10:00:00Z", 0)):
        conn.execute(
            "INSERT INTO jpk_v7k_wysylka (okres, tryb_autoryzacji, srodowisko, status, wyslano_ts) "
            "VALUES ('2027-01', 'dane_autoryzujace', 'prod', 'przetworzone', ?)",
            (chwila,),
        )
        conn.commit()
        assert len(_korekty_ewidencji_skrzynki(conn, date(2027, 3, 2))) == zostaje


def test_korekta_ewidencji_bez_wpisu_dowodu_w_dzienniku_zostaje(cfg_i_baza_kwartalny):
    """SB3: dowód jest w tabeli, ale nie ma wpisu dziennika, więc program nie wie, kiedy trafił do niego. Nie zgaduje:
    pozycja zostaje także po złożeniu 2.03.2027."""
    cfg, conn = cfg_i_baza_kwartalny
    _wdt(cfg, conn, data="2026-12-15", wartosc="20000,00")
    conn.execute(
        "INSERT INTO dowod_wywozu_przemieszczenia (przemieszczenie_id, data_otrzymania, dokument) "
        "VALUES ((SELECT id FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = 'WEW/2026/0001'), "
        "'2027-02-27', 'CMR 2027/0001')"
    )
    conn.commit()
    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-03-02", okres="2027-01")
    assert len(_korekty_ewidencji_skrzynki(conn, date(2027, 3, 3))) == 1


def test_kwartalny_dowod_przed_terminem_ewidencji_nie_daje_korekty(cfg_i_baza_kwartalny):
    """Dowód 10.05.2027 jest przed terminem ewidencji za kwiecień (25.05.2027): 0 % wchodzi w kwietniu bez korekty."""
    cfg, conn = cfg_i_baza_kwartalny
    _wdt(cfg, conn)
    _dowod(conn, data="2027-05-10")

    assert _korekty_ewidencji_skrzynki(conn, date(2027, 6, 11)) == []
    assert not any("korektą JPK_V7K" in o for o in dane.zbierz(conn, "2027-04", z_nadwyzka=False).uwagi_pozycji)


def test_stawka_krajowa_odmawia_bez_zapisu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    def stawka(numer: str, wartosc: str) -> None:
        uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(conn, kontekst=_kontekst(), numer=numer, stawka_vat=wartosc)

    with pytest.raises(NieprawidloweDaneError, match="wpisz 23, 8 albo 5"):
        stawka("WEW/2027/0001", "7")
    with pytest.raises(NieprawidloweDaneError, match="Brak przemieszczenia o numerze WEW/2027/0009"):
        stawka("WEW/2027/0009", "23")
    assert conn.execute("SELECT stawka_krajowa FROM rejestr_vat_przemieszczenie").fetchone() == (None,)
    uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", powod="pomyłka"
    )
    with pytest.raises(NieprawidloweDaneError, match="zostało anulowane"):
        stawka("WEW/2027/0001", "23")


def test_stawka_krajowa_tylko_dla_wdt_wylaczenie_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="dotyczą WDT. Przemieszczenie WEW/2027/0001 jest rodzaju wylaczenie"):
        uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23")


def test_cli_przemieszczenie_stawka_zapisuje_i_odmawia_nieznanego_numeru(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat"]
    assert main(argumenty + ["przemieszczenie", "--rodzaj", "wdt", "--data", "2027-03-15", "--kraj", "DE",
                             "--nr-vat-ue", "DE123456789", "--wartosc", "20000,00"]) == 0
    capsys.readouterr()
    assert main(argumenty + ["przemieszczenie-stawka", "--numer", "WEW/2027/0009", "--stawka", "8"]) == 1
    assert "Brak przemieszczenia o numerze WEW/2027/0009" in capsys.readouterr().out
    assert main(argumenty + ["przemieszczenie-stawka", "--numer", "WEW/2027/0001", "--stawka", "23"]) == 0
    assert "Zapisano stawkę krajową 23 % dla przemieszczenia WEW/2027/0001." in capsys.readouterr().out
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT stawka_krajowa FROM rejestr_vat_przemieszczenie").fetchone() == ("23",)
    finally:
        conn.close()


def test_wysylka_bez_numeru_wlasnego_przechodzi_i_zapisuje_brak(cfg_i_baza):
    """Numer VAT UE podatnika w kraju magazynu nie jest warunkiem wysyłki (art. 13h ust. 2): pusty numer
    zapisuje się jako brak, a nie jako odmowa."""
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn, nr_vat_wlasny="")
    assert conn.execute("SELECT nr_vat_wlasny FROM rejestr_vat_call_off WHERE id = ?", (id_wysylki,)).fetchone() == (
        None,
    )


def test_ustanie_wysylki_bez_numeru_wlasnego_wymaga_numeru_i_zapisuje_go_w_wdt(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn, nr_vat_wlasny="")
    with pytest.raises(NieprawidloweDaneError, match="nie ma numeru VAT UE podatnika w kraju magazynu"):
        uslugi_rejestr_vat.ustanie_call_off(
            cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="utrata",
            wartosc="1000,00",
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0

    _id, dowod, _uwaga = uslugi_rejestr_vat.ustanie_call_off(
        cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="utrata",
        wartosc="1000,00", nr_vat_wlasny="de 123456789",
    )
    assert conn.execute(
        "SELECT nr_vat_ue, k_21 FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ?", (dowod,)
    ).fetchone() == ("DE123456789", "1000.00")


def test_rozlicz_z_numerem_niezgodnym_z_wysylka_jest_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)  # numer DE123456789
    with pytest.raises(NieprawidloweDaneError, match="nie jest numerem wysyłki"):
        uslugi_rejestr_vat.rozlicz_call_off(
            cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11",
            nr_vat_wlasny="DE999999999",
        )
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_przejecie_powrot_i_ustanie_z_przyszlosci_sa_odmowa(cfg_i_baza, monkeypatch):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 3, 15))
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        uslugi_rejestr_vat.przejecie_call_off(
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-06-01", wartosc="4000,00"
        )
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        uslugi_rejestr_vat.powrot_call_off(
            conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-06-01", wartosc="4000,00"
        )
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        uslugi_rejestr_vat.ustanie_call_off(
            cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-06-01", powod="utrata",
            wartosc="4000,00",
        )
    assert _liczba(conn, "rejestr_vat_call_off_zdarzenie") == 0
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_lista_zdarzen_podaje_numer_takze_wysylki_zamknietej(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    numer = uslugi_rejestr_vat.przejecie_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-02-01", wartosc=""
    )
    assert rv_przemieszczenia.wiersz_call_off(conn, id_wysylki).zamknieta
    assert rv_przemieszczenia.otwarte(conn) == ()
    assert [(z.id, z.call_off_id, z.rodzaj, z.wartosc) for z in rv_przemieszczenia.zdarzenia_call_off(conn)] == [
        (numer, id_wysylki, "przejecie", Decimal("15000.00"))
    ]


def test_powrot_wylaczenia_pkt_8_po_terminie_nie_podpowiada_daty(cfg_i_baza, monkeypatch):
    cfg, conn = cfg_i_baza
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2029, 12, 1))
    uslugi_rejestr_vat.zapisz_przemieszczenie(
        cfg, conn, kontekst=_kontekst(), rodzaj="wylaczenie", data="2027-05-02", kraj="DE", wartosc="3000,00",
        punkt="8", opis="Maszyna", ilosc="1 szt.",
    )
    dowod = conn.execute("SELECT dowod_sprzedazy FROM rejestr_vat_przemieszczenie").fetchone()[0]
    with pytest.raises(NieprawidloweDaneError) as blad:
        rv_przemieszczenia.zamknij_wylaczenie_powrotem(conn, dowod=dowod, data_powrotu=date(2029, 11, 2))
    # Powrót po terminie to nie powrót z wyłączenia: komunikat nie każe wpisywać innej daty powrotu.
    assert "Wpisz dzień" not in str(blad.value)
    assert "ustanie wyłączenia" in str(blad.value)
    assert "WNT" in str(blad.value)
    assert conn.execute("SELECT data_powrotu FROM rejestr_vat_przemieszczenie").fetchone() == (None,)


def test_wpis_wylaczenia_z_powrotem_w_przyszlosci_jest_odmowa(monkeypatch):
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2028, 6, 1))
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        rv_przemieszczenia.przygotuj(
            rodzaj="wylaczenie", data=date(2027, 5, 2), kraj="DE", wartosc=Decimal("3000"), punkt="6",
            data_powrotu=date(2028, 12, 1), opis="Maszyna", ilosc="1 szt.",
        )


def test_przemieszczenie_z_data_z_przyszlosci_jest_odmowa_bez_wiersza(cfg_i_baza, monkeypatch):
    # Dzisiaj 10.05.2027, WDT z datą 10.05.2028. Data przemieszczenia w przyszłości to odmowa przed zapisem.
    cfg, conn = cfg_i_baza
    monkeypatch.setattr(rv_przemieszczenia, "_dzisiaj", lambda: date(2027, 5, 10))
    with pytest.raises(NieprawidloweDaneError, match="w przyszłości"):
        _wdt(cfg, conn, data="2028-05-10")
    assert _liczba(conn, "rejestr_vat_przemieszczenie") == 0


def test_vat_ue_bez_dowodu_pomija_wdt_z_uwaga_i_nie_odmawia(cfg_i_baza):
    """WDT bez dowodu w miesiącu obowiązku nie blokuje VAT-UE ani JPK. Liczby policzone ręcznie: WDT 20 000,00 zł
    z 15.03.2027 bez dowodu wypada z kwietnia (obowiązek 15.04.2027). WDT 5 000,00 zł z 20.03.2027 ma dowód z 10.05.2027,
    przed terminem 25.05.2027, więc 0 % w kwietniu. VAT-UE za kwiecień to 5 000 zł z uwagą; JPK K_21 też 5 000,00 zł."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)  # WEW/2027/0001, 20 000,00 zł, bez dowodu
    _wdt(cfg, conn, data="2027-03-20", wartosc="5000,00", nr="DE987654321")  # WEW/2027/0002
    _dowod(conn, numer="WEW/2027/0002", data="2027-05-10")

    stan = vat_dane.zbierz(conn, "2027-04")
    assert stan.pozycje == {("WDT", "DE", "987654321", 1): 5000}
    assert len(stan.wykluczone) == 1
    assert "WEW/2027/0001" in stan.wykluczone[0]
    assert any("WEW/2027/0001" in o for o in stan.ostrzezenia)
    assert uslugi_vat_ue.informacja_wymagana(conn, "2027-04") is True

    jpk = dane.zbierz(conn, "2027-04")
    assert jpk.k_21 == Decimal("5000.00")
    assert jpk.odmowy_pozycji == ()
    assert any("WEW/2027/0001" in o and "brak dowodu wywozu" in o for o in jpk.uwagi_pozycji)

    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-04", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Dc>5000</P_Dc>" in xml


def test_vat_ue_dowod_po_terminie_idzie_korekta_z_uwaga_bez_odmowy(cfg_i_baza):
    """Dowód 10.06.2027 po terminie 25.05.2027 za kwiecień: WDT 20 000,00 zł wchodzi do VAT-UE za kwiecień (korekta,
    art. 42 ust. 12a), a uwaga o tym nie odmawia informacji ani pliku."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn)
    _dowod(conn, data="2027-06-10")

    stan = vat_dane.zbierz(conn, "2027-04")
    assert stan.pozycje == {("WDT", "DE", "123456789", 1): 20000}
    assert stan.wykluczone == ()
    assert any("art. 42 ust. 12a" in o and "WEW/2027/0001" in o for o in stan.ostrzezenia)

    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-04", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Dc>20000</P_Dc>" in xml


def test_vat_ue_wdt_z_15_05_dowod_02_08_korekta_za_czerwiec_bez_odmowy(cfg_i_baza):
    """WDT z 15.05.2027 ma obowiązek 15.06.2027, więc okres 2027-06 (art. 20 ust. 1 i 5 ustawy o VAT). Dowód z 02.08.2027
    przyszedł po terminie deklaracji za czerwiec (25.07.2027), więc 0 % wraca do czerwca korektą (art. 42 ust. 12a).
    VAT-UE za czerwiec niesie 20 000,00 zł z uwagą, a uwaga nie odmawia ani informacji, ani pliku."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2027-05-15")
    _dowod(conn, data="2027-08-02")

    stan = vat_dane.zbierz(conn, "2027-06")
    assert stan.pozycje == {("WDT", "DE", "123456789", 1): 20000}
    assert stan.wykluczone == ()
    assert any("art. 42 ust. 12a" in o and "WEW/2027/0001" in o for o in stan.ostrzezenia)

    wynik = uslugi_vat_ue.generuj(cfg, conn, "2027-06", "VAT-UE", kontekst=_kontekst(), data_wytworzenia=_WYTWORZONO)
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok
    assert b"<P_Dc>20000</P_Dc>" in xml


# --- Dowód wywozu i stawka krajowa WDT z przemieszczenia (art. 42 ust. 12, 12a i 14 ustawy o VAT) ---------
#
# Liczby policzone RĘCZNIE: WDT 15.03.2027 (obowiązek 15.04.2027, okres 2027-04, termin deklaracji
# 25.05.2027, termin czerwca 25.06.2027). Dowód przed 25.05.2027 daje 0 % w kwietniu. Bez dowodu do
# 25.05.2027 WDT idzie za czerwiec 2027 (kolejny po następnym okres) ze stawką krajową: 10 000,00 zl
# x 23 % = 2 300,00 zł VAT, K_19 = 10 000,00, K_20 = 2 300,00.


def test_wdt_10000_z_dowodem_w_terminie_jest_w_k21_okresu_obowiazku(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")
    _dowod(conn, "WEW/2027/0001", "2027-05-10")

    jpk = dane.zbierz(conn, "2027-04")
    assert jpk.k_21 == Decimal("10000.00")
    assert [(w.dowod_sprzedazy, dict(w.kwoty)) for w in jpk.sprzedaz] == [
        ("WEW/2027/0001", {"k_21": Decimal("10000.00")})
    ]


def test_wdt_10000_bez_dowodu_wchodzi_ze_stawka_krajowa_dwa_okresy_dalej(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")

    # Bez dowodu kwiecień nie ma 0 %, a dostawa wypada z JPK; bez stawki czerwiec odmawia z komendą.
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("0")
    czerwiec = dane.zbierz(conn, "2027-06")
    assert [w for w in czerwiec.sprzedaz if w.dowod_sprzedazy == "WEW/2027/0001"] == []
    assert len(czerwiec.odmowy_pozycji) == 1
    assert "stawki nie ma" in czerwiec.odmowy_pozycji[0]
    assert "przemieszczenie-stawka --numer WEW/2027/0001 --stawka 23|8|5" in czerwiec.odmowy_pozycji[0]

    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23"
    )

    czerwiec = dane.zbierz(conn, "2027-06")
    assert czerwiec.odmowy_pozycji == ()
    assert [dict(w.kwoty) for w in czerwiec.sprzedaz if w.dowod_sprzedazy == "WEW/2027/0001"] == [
        {"k_19": Decimal("10000.00"), "k_20": Decimal("2300.00")}
    ]
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("0")


def test_dowod_po_terminie_kwietnia_wykazuje_wdt_korekta_w_okresie_obowiazku(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")
    # 10.06.2027 jest po terminie kwietnia (25.05.2027): 0 % wraca do kwietnia korektą (art. 42 ust. 12a).
    _dowod(conn, "WEW/2027/0001", "2027-06-10")

    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("10000.00")
    assert [w for w in dane.zbierz(conn, "2027-06").sprzedaz if w.dowod_sprzedazy == "WEW/2027/0001"] == []


def test_dowod_z_przyszlosci_i_drugi_dowod_to_odmowa_bez_zapisu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")
    with pytest.raises(NieprawidloweDaneError, match="z przyszłości"):
        _dowod(conn, "WEW/2027/0001", "2028-07-01")
    with pytest.raises(NieprawidloweDaneError, match="opis dowodu"):
        uslugi_rejestr_vat.zapisz_dowod_przemieszczenia(
            conn, kontekst=_kontekst(), numer="WEW/2027/0001", data_otrzymania="2027-05-10", dokument="  "
        )
    assert _liczba(conn, "dowod_wywozu_przemieszczenia") == 0
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'"
    ).fetchone() == (0,)

    _dowod(conn, "WEW/2027/0001", "2027-05-10")
    with pytest.raises(NieprawidloweDaneError, match="ma już dowód"):
        _dowod(conn, "WEW/2027/0001", "2027-05-11")
    assert conn.execute("SELECT data_otrzymania, dokument FROM dowod_wywozu_przemieszczenia").fetchall() == [
        ("2027-05-10", "CMR 2027/0001")
    ]
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'"
    ).fetchone() == (1,)


def test_dowod_przed_przemieszczeniem_to_odmowa_bez_zapisu(cfg_i_baza):
    """Literówka w roku: WDT wyjechał 12.04.2027, a dowód ma datę 10.05.2026. Dowód nie może przyjść przed wywozem,
    więc program odmawia i nie zapisuje wiersza. Data 10.05.2026 nie jest z przyszłości (dziś 1.06.2028), więc to
    sprawdza tylko porównanie z datą przemieszczenia."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2027-04-12", wartosc="10000,00")
    with pytest.raises(NieprawidloweDaneError, match="przed datą przemieszczenia 12.04.2027"):
        _dowod(conn, "WEW/2027/0001", "2026-05-10")
    assert _liczba(conn, "dowod_wywozu_przemieszczenia") == 0
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.przemieszczenie.dowod'"
    ).fetchone() == (0,)


def test_dowod_na_wnt_i_wylaczenie_to_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="dotyczą WDT"):
        _dowod(conn, "WEW/2027/0001", "2027-03-01")
    assert _liczba(conn, "dowod_wywozu_przemieszczenia") == 0


def test_przemieszczenie_sprzed_0424_bez_dowodu_zostaje_przy_0_procent(cfg_i_baza):
    """Przemieszczenie zapisane przed migracją 0424 nie zmienia stawki po cichu: JPK wykazuje je jak dotychczas,
    a skrzynka pokazuje pozycję do uzupełnienia z drogą do dowodu albo stawki."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")
    conn.execute("UPDATE rejestr_vat_przemieszczenie SET zapisany_przed_0424 = 1")

    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("10000.00")
    pozycje = rv_nabycie.brakujace_wywozu_przemieszczen(conn, date(2028, 6, 1))
    assert [(p.rodzaj_pozycji, p.numer_przemieszczenia, p.termin) for p in pozycje] == [
        ("brak_dowodu", "WEW/2027/0001", None)
    ]
    assert "przed migracją 0424" in pozycje[0].komunikat
    assert "przemieszczenie-dowod --numer WEW/2027/0001" in pozycje[0].naprawa

    uslugi_rejestr_vat.zapisz_stawke_przemieszczenia(
        conn, kontekst=_kontekst(), numer="WEW/2027/0001", stawka_vat="23"
    )
    # Decyzja o stawce przenosi wykazanie na zasady art. 42 ust. 12, tak jak dla nowego przemieszczenia.
    assert dane.zbierz(conn, "2027-04").k_21 == Decimal("0")
    assert dane.zbierz(conn, "2027-06").odmowy_pozycji == ()
    assert rv_nabycie.brakujace_wywozu_przemieszczen(conn, date(2028, 6, 1)) == ()


def test_brak_dowodu_przed_terminem_to_pozycja_skrzynki_z_numerem_wew(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")

    # Tak jak przy fakturze: brak dowodu przed terminem to pozycja z terminem, a stawka krajowa za okres 2027-06
    # (wykazanie bez dowodu) to osobna pozycja z terminem tego okresu.
    pozycje = rv_nabycie.brakujace_wywozu_przemieszczen(conn, date(2027, 5, 10))
    assert [(p.rodzaj_pozycji, p.termin, p.numer_przemieszczenia) for p in pozycje] == [
        ("brak_dowodu", date(2027, 5, 25), "WEW/2027/0001"),
        ("brak_stawki", rv_nabycie.termin_deklaracji("2027-06"), "WEW/2027/0001"),
    ]
    assert "daje stawkę 0 %" in pozycje[0].komunikat
    assert "rejestr-vat przemieszczenie-dowod --numer WEW/2027/0001" in pozycje[0].naprawa
    assert "rejestr-vat przemieszczenie-stawka --numer WEW/2027/0001 --stawka 23|8|5" in pozycje[1].naprawa


def test_cli_dowod_i_stawka_przemieszczenia(repo, capsys):
    _profil_vat_w_repo(repo)
    argumenty = ["--config", str(repo / "config.toml"), "rejestr-vat"]
    assert main(argumenty + ["przemieszczenie", "--rodzaj", "wdt", "--data", "2027-03-15", "--kraj", "DE",
                             "--nr-vat-ue", "DE123456789", "--wartosc", "10000,00"]) == 0
    capsys.readouterr()

    assert main(argumenty + ["przemieszczenie-dowod", "--numer", "WEW/2027/0001",
                             "--data-otrzymania", "2027-05-10", "--dokument", "CMR 2027/0001"]) == 0
    assert "Zapisano dowód wywozu przemieszczenia WEW/2027/0001 z dnia 2027-05-10" in capsys.readouterr().out
    assert main(argumenty + ["przemieszczenie-dowod", "--numer", "WEW/2027/0001",
                             "--data-otrzymania", "2027-05-11", "--dokument", "CMR 2027/0002"]) == 1
    assert "ma już dowód" in capsys.readouterr().out
    assert main(argumenty + ["przemieszczenie-stawka", "--numer", "WEW/2027/0001", "--stawka", "8"]) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT stawka_krajowa FROM rejestr_vat_przemieszczenie").fetchone() == ("8",)
    finally:
        conn.close()


# --- Plik JPK bez stawki krajowej się nie tworzy -----------------------------------------------------
# Liczby policzone RĘCZNIE: WDT 10 000,00 zł z 15.03.2027 bez dowodu i bez stawki wchodzi ze stawką krajową
# za czerwiec 2027 (miesięcznie) albo za wrzesień 2027 (kwartalnie). Plik bez tej dostawy zaniżyłby podatek
# (przy 23 % o 2 300,00 zł), więc program nie zapisuje ani XML, ani wiersza deklaracji.


@pytest.mark.parametrize(
    "czestotliwosc, okres, generuj, tabela",
    [
        ("miesieczna", "2027-06", uslugi_jpk.generuj_v7m, "jpk_v7m_deklaracja"),
        ("kwartalna", "2027-09", uslugi_jpk.generuj_v7k, "jpk_v7k_deklaracja"),
    ],
)
def test_jpk_bez_stawki_krajowej_nie_zapisuje_pliku_ani_wiersza(tmp_path, czestotliwosc, okres, generuj, tabela):
    cfg, conn = _baza_z_profilem_vat(tmp_path, "czynny", czestotliwosc_jpk=czestotliwosc)
    try:
        _wdt(cfg, conn, wartosc="10000,00")
        # Działalność zaczęła się przed rokiem sprzedaży bez ewidencji za 2026: zero bierze się z potwierdzenia podatnika,
        # inaczej kontrola małego podatnika odmawia przed kontrolą stawki, którą ten test sprawdza.
        uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=_kontekst(), rok=2026)
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, okres, "0", kontekst=_kontekst())

        with pytest.raises(VatJpkError) as blad:
            generuj(cfg, conn, okres, kontekst=_kontekst())

        assert blad.value.kod == "jpk.brak_stawki_krajowej"
        assert "rejestr-vat przemieszczenie-stawka --numer WEW/2027/0001" in str(blad.value)
        assert _liczba(conn, tabela) == 0
        assert list(cfg.sciezka("biezace").rglob("JPK_V7*")) == []
    finally:
        conn.close()


def test_wysylka_jpk_bez_stawki_krajowej_odmawia_przed_porownaniem_pliku(cfg_i_baza):
    # Plik zapisany przed brakiem stawki zgadzałby się z danymi bez tej dostawy, więc wysyłka odmawia tak jak generacja.
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, wartosc="10000,00")

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk._wymagaj_zgodnosci_pliku_v7m(cfg, conn, "2027-06", b"<JPK/>")

    assert blad.value.kod == "jpk.brak_stawki_krajowej"
    assert "Nic nie wysłano" in str(blad.value)


def test_zalegla_wysylka_call_off_blokuje_zamkniecie_miesiaca_za_termin_wdt(cfg_i_baza):
    # Wysyłka z 10.01.2027, termin 10.01.2028, bez przejęcia i rozliczenia. WDT z art. 13 ust. 3 wypadłby 11.01.2028,
    # a obowiązek jego rozliczenia to 15.02.2028. Za luty 2028 zaległość odmawia zamknięcia miesiąca, a nie blokuje wysyłki.
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2028-02")

    zalegle = [p for p in stan.problemy if p.kod == "call_off_zalegly"]
    assert len(zalegle) == 1
    assert zalegle[0].numer_dokumentu == f"wysyłka {id_wysylki}"
    assert zalegle[0].blokuje_zamkniecie is True
    assert zalegle[0].blokuje_wysylke is False
    assert zalegle[0].obchodzalna is False
    assert "rejestr-vat call-off rozlicz --id" in zalegle[0].rozwiazanie


def test_wysylka_po_terminie_bez_przejecia_podaje_przejecie_jako_pierwsza_droge(cfg_i_baza):
    """Wysyłka z 10.01.2027, termin 10.01.2028, bez przejęcia. Odmowa JPK za luty 2028 i pozycja skrzynki
    (1.02.2028) mają podać przejęcie z datą w terminie jako pierwszą drogę. Treść "Nabywca nie przejął" to
    błąd: nie wiadomo, czy nabywca przejął towar, tylko czy wpisano przejęcie."""
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="call-off przejecie"):
        rv_przemieszczenia.sprawdz_zaleglosci(conn, "2028-02")

    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2028, 2, 1))
    pozycje = [p for p in wynik.pozycje if p.identyfikator.startswith("call-off-po-terminie:")]
    assert len(pozycje) == 1
    assert "Nie ma wpisanego przejęcia" in pozycje[0].zdanie
    assert "Nabywca nie przejął" not in pozycje[0].zdanie
    assert pozycje[0].naprawa.startswith("Nabywca przejął towar: `rejestr-vat call-off przejecie`")


def test_zalegla_wysylka_w_stanie_miesiaca_podaje_przejecie_jako_pierwsza_droge(cfg_i_baza):
    """Ta sama zaległa wysyłka co w skrzynce: rozwiązanie w stanie miesiąca (ekran zamknięcia) zaczyna się od
    przejęcia z datą w terminie, żeby wszystkie miejsca podawały tę samą drogę."""
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn)

    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, "2028-02")

    zalegle = [p for p in stan.problemy if p.kod == "call_off_zalegly"]
    assert len(zalegle) == 1
    assert zalegle[0].rozwiazanie.startswith("`rejestr-vat call-off przejecie`")
def test_otwarta_wysylka_nie_wywraca_kalendarza_za_rok(cfg_i_baza):
    # Wysyłka z 10.03.2026 bez konwersji: WDT z art. 13 ust. 3 wypada 11.03.2027, obowiązek 15.04.2027, więc zaległość
    # przypada na 2027-04. Kalendarz za cały 2027 rok tylko czyta terminy i nie zgłasza tej zaległości jako wyjątku.
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn, data_wysylki="2026-03-10", data_wprowadzenia="2026-03-10")

    terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, date(2027, 1, 1), date(2027, 12, 31))

    assert terminy


def test_os_podatkow_roku_nie_wywraca_sie_na_otwartej_wysylce_z_konwersja(cfg_i_baza):
    # Ta sama wysyłka co w kalendarzu: konwersja 11.03.2027, obowiązek 15.04.2027. Oś podatków za 2027 rok czyta
    # tylko i nie ma wyjątku call_off_zaleglosc za kwiecień, bo ta zaległość nie blokuje odczytu.
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn, data_wysylki="2026-03-10", data_wprowadzenia="2026-03-10")

    os_roku = uslugi_os_podatkow.os_podatkow(cfg, conn, 2027, dzisiaj=date(2027, 1, 5))

    assert os_roku is not None


def test_generuj_vat_ue_po_obowiazku_nadal_odmawia_zaleglej_wysylki(cfg_i_baza):
    # Odczyt zaległości nie wypuszcza VAT-UE za miesiąc, w którym WDT z konwersji ma obowiązek: informacja nie powstaje,
    # dopóki wysyłka nie zostanie rozliczona.
    cfg, conn = cfg_i_baza
    _wysylka(cfg, conn, data_wysylki="2026-03-10", data_wprowadzenia="2026-03-10")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_ue.generuj(cfg, conn, "2027-04", "VAT-UE", kontekst=_kontekst())

    assert blad.value.kod == "rejestr_vat.call_off_zaleglosc"
    assert conn.execute("SELECT COUNT(*) FROM vat_ue_informacja").fetchone()[0] == 0


def test_rozliczenie_call_off_w_zamknietym_miesiacu_przechodzi_i_zaleglosc_znika(cfg_i_baza):
    # WDT z rozliczenia 11.01.2028 ma obowiązek 15.02.2028, więc wchodzi w luty 2028. Luty jest zamknięty w KPiR: program
    # rozlicza bez odmowy, bez złożonego JPK nie ma uwagi, a zaległość za luty znika.
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2028-02')")
    assert [w.id for w in rv_przemieszczenia.zaleglosci(conn, "2028-02")] == [id_wysylki]

    id_przem, numer, uwaga = uslugi_rejestr_vat.rozlicz_call_off(
        cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
    )

    assert uwaga is None
    assert numer.startswith("WEW/2028/")
    assert conn.execute("SELECT okres FROM rejestr_vat_przemieszczenie WHERE id = ?", (id_przem,)).fetchone()[0] == "2028-02"
    assert rv_przemieszczenia.zaleglosci(conn, "2028-02") == ()


def test_rozliczenie_call_off_w_miesiacu_ze_zlozonym_jpk_niesie_uwage_o_korekcie(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    _zloz_recznie(conn, "JPK_V7M", "2028-02")

    _id_przem, _numer, uwaga = uslugi_rejestr_vat.rozlicz_call_off(
        cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
    )

    assert uwaga is not None
    assert "art. 109 ust. 3e" in uwaga


def test_ustanie_call_off_w_zamknietym_miesiacu_przechodzi_bez_odmowy(cfg_i_baza):
    # Ustanie 1.09.2027 daje WDT z obowiązkiem 15.10.2027, więc okresem WDT jest październik 2027. Ten miesiąc jest zamknięty.
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2027-10')")

    id_przem, numer, uwaga = uslugi_rejestr_vat.ustanie_call_off(
        cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-09-01", powod="utrata"
    )

    assert uwaga is None
    assert numer.startswith("WEW/2027/")
    assert conn.execute("SELECT okres FROM rejestr_vat_przemieszczenie WHERE id = ?", (id_przem,)).fetchone()[0] == "2027-10"


def test_ustanie_wylaczenia_za_miesiac_ze_zlozonym_jpk_i_vat_ue_mowi_o_korekcie(cfg_i_baza, monkeypatch):
    cfg, conn = cfg_i_baza
    _wylaczenie(cfg, conn, data="2027-03-01")
    _zloz_recznie(conn, "JPK_V7M", "2027-03")
    monkeypatch.setattr(uslugi_vat_ue, "zlozona", lambda _conn, okres: okres == "2027-03")

    komunikat = uslugi_rejestr_vat.ustanie_wylaczenia(
        cfg, conn, kontekst=_kontekst(), dowod="WEW/2027/0001", na_dzien="2027-03-10", nr_vat_ue="DE123456789"
    )

    assert komunikat.startswith("Ustanie wyłączenia WEW/2027/0001: WDT WEW/2027/0002 z dnia 2027-03-10, okres 2027-03.")
    assert "art. 109 ust. 3e" in komunikat
    assert "art. 101" in komunikat


def test_zapis_call_off_za_miesiac_ze_zlozonym_vat_ue_niesie_uwage_o_grupie_4(cfg_i_baza, vat_ue_zlozony):
    cfg, conn = cfg_i_baza
    vat_ue_zlozony(("pozycja",), okres_zlozony="2027-03")

    id_wysylki, uwaga = uslugi_rejestr_vat.zapisz_call_off(
        cfg,
        conn,
        kontekst=_kontekst(),
        nazwa_nabywcy="Muster GmbH",
        nr_vat_nabywcy="DE987654321",
        nr_vat_wlasny="DE123456789",
        data_wysylki="2027-03-10",
        data_wprowadzenia="2027-03-10",
        wartosc="15000,00",
        adres_magazynu="Lagerstrasse 1, 10115 Berlin",
        opis="pompy hydrauliczne",
        ilosc="120 sztuk",
    )

    assert id_wysylki > 0
    assert uwaga is not None
    assert "grupy 4" in uwaga
    assert "vat-ue odnotuj-call-off --okres 2027-03 --potwierdzam a1b2c3d4e5f6" in uwaga


def test_zapis_call_off_za_miesiac_bez_zlozonego_vat_ue_nie_ma_uwagi(cfg_i_baza, monkeypatch):
    cfg, conn = cfg_i_baza
    monkeypatch.setattr(uslugi_vat_ue, "zlozona", lambda _conn, _okres: False)

    _id, uwaga = uslugi_rejestr_vat.zapisz_call_off(
        cfg,
        conn,
        kontekst=_kontekst(),
        nazwa_nabywcy="Muster GmbH",
        nr_vat_nabywcy="DE987654321",
        nr_vat_wlasny="DE123456789",
        data_wysylki="2027-03-10",
        data_wprowadzenia="2027-03-10",
        wartosc="15000,00",
        adres_magazynu="Lagerstrasse 1, 10115 Berlin",
        opis="pompy hydrauliczne",
        ilosc="120 sztuk",
    )

    assert uwaga is None


@pytest.fixture
def vat_ue_zlozony(monkeypatch):
    """Informacja VAT-UE za 2027-10 złożona i z pozycjami call-off do odnotowania. Podmienia odczyt listy, bo jej prawdziwy
    odczyt wymaga zapisanej informacji z rejestrem VAT-UE, a ta droga nie jest przedmiotem testu."""

    def ustaw(pozycje: tuple[object, ...], okres_zlozony: str = "2027-10") -> None:
        monkeypatch.setattr(uslugi_vat_ue, "zlozona", lambda _conn, okres: okres == okres_zlozony)
        monkeypatch.setattr(
            uslugi_vat_ue,
            "lista_call_off",
            lambda _conn, okres: uslugi_vat_ue.ListaCallOff(okres=okres, pozycje=pozycje, kod="a1b2c3d4e5f6"),
        )

    return ustaw


def test_anulowanie_wdt_z_call_off_w_zamknietym_miesiacu_przechodzi_i_niesie_korekte(cfg_i_baza):
    """WDT z rozliczenia call-off wpisuje się w swój okres. Gdy ten okres jest zamknięty i JPK za niego złożony,
    anulowanie przechodzi, wysyłka wraca do otwartych, a komunikat mówi o korekcie JPK za ten okres."""
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    id_przem, numer, _uwaga = uslugi_rejestr_vat.rozlicz_call_off(
        cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
    )
    okres = conn.execute("SELECT okres FROM rejestr_vat_przemieszczenie WHERE id = ?", (id_przem,)).fetchone()[0]
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES (?)", (okres,))
    _zloz_recznie(conn, "JPK_V7M", okres)

    komunikat = uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg, conn, kontekst=_kontekst(), dowod=numer, powod="pomyłka w dacie"
    )

    assert komunikat.startswith(f"Anulowano przemieszczenie {numer}.")
    assert "art. 109 ust. 3e" in komunikat
    assert [w.id for w in rv_przemieszczenia.zaleglosci(conn, okres)] == [id_wysylki]


def test_anulowanie_wdt_z_call_off_bez_zlozonego_jpk_nie_ma_korekty(cfg_i_baza):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    _id_przem, numer, _uwaga = uslugi_rejestr_vat.rozlicz_call_off(
        cfg, conn, kontekst=_kontekst(), call_off_id=id_wysylki, na_dzien="2028-01-11"
    )

    komunikat = uslugi_rejestr_vat.anuluj_przemieszczenie(
        cfg, conn, kontekst=_kontekst(), dowod=numer, powod="pomyłka w dacie"
    )

    assert komunikat == f"Anulowano przemieszczenie {numer}."


def test_powrot_call_off_z_pozycjami_do_odnotowania_podaje_polecenie_z_kodem(cfg_i_baza, vat_ue_zlozony):
    """Powrót towaru zmienia pozycję grupy 4 w miesiącu powrotu. Gdy za ten miesiąc złożono VAT-UE i są pozycje do
    odnotowania, uwaga podaje polecenie z kodem listy, a nie ogólne wezwanie do korekty."""
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    vat_ue_zlozony(("pozycja",))

    _zdarzenie, uwaga = uslugi_rejestr_vat.powrot_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-10-05"
    )

    assert uwaga is not None
    assert "vat-ue odnotuj-call-off --okres 2027-10 --potwierdzam a1b2c3d4e5f6" in uwaga


def test_powrot_call_off_bez_pozycji_do_odnotowania_nie_ma_uwagi(cfg_i_baza, vat_ue_zlozony):
    cfg, conn = cfg_i_baza
    id_wysylki = _wysylka(cfg, conn)
    vat_ue_zlozony(())

    _zdarzenie, uwaga = uslugi_rejestr_vat.powrot_call_off(
        conn, kontekst=_kontekst(), call_off_id=id_wysylki, data="2027-10-05"
    )

    assert uwaga is None


def test_wdt_z_miesiaca_bez_metody_jpk_odmawia_zamiast_zgadywac(cfg_i_baza, monkeypatch):
    """Ręcznie: WDT 20 000,00 zł z 15.12.2026 ma obowiązek 15.01.2027, czyli okres 2027-01. Ten miesiąc nie ma metody JPK
    (kartoteka bez częstotliwości), więc stawka krajowa bez dowodu może wypaść w marcu albo w kwietniu. Program odmawia
    z numerem WEW i nie wstawia wiersza do marca. Odmowa w VAT-UE i w uwagach JPK ma ten sam numer."""
    cfg, conn = cfg_i_baza
    _wdt(cfg, conn, data="2026-12-15", wartosc="20000,00")
    oryginalna = podatki_profil.jpk_kwartalny

    def bez_metody_za_styczen(conn_, okres, *args, **kwargs):
        return None if okres == "2027-01" else oryginalna(conn_, okres, *args, **kwargs)

    monkeypatch.setattr(podatki_profil, "jpk_kwartalny", bez_metody_za_styczen)

    jpk = dane.zbierz(conn, "2027-03")
    assert any("WEW/2026/0001" in odmowa and "2027-01" in odmowa for odmowa in jpk.odmowy_pozycji)
    assert all(w.dowod_sprzedazy != "WEW/2026/0001" for w in jpk.sprzedaz)

    with pytest.raises(NieprawidloweDaneError, match="WEW/2026/0001"):
        rv_nabycie.wdt_przemieszczen_bez_wykazania(conn, "2027-01")
    with pytest.raises(NieprawidloweDaneError, match="WEW/2026/0001"):
        rv_nabycie.uwagi_przemieszczen_do_okresu(conn, "2027-03")
