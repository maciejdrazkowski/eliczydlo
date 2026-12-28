"""Faktura korygująca sprzedaży FA(3) (`RodzajFaktury=KOR`, seria FK).

Scenariusz z pierwszego użycia (
FV/2026/2 dla P.P.H.U. „Orion” (podmiot
powiązany, TP), jedna pozycja 600.00 netto 23% — korekta FK/2026/1 z
19.10.2026 na 900.00 netto, nowy termin płatności 2026-10-23,
`TypKorekty`=1. Różnica +300.00 / +69.00 / +369.00.

Wszystko na piaskownicy (`tmp_path`), KSeF i biała lista przez
`httpx.MockTransport` — żadnego ruchu sieciowego i żadnej prawdziwej bazy.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.core import db, stop_9a
from eliczydlo.bledy import FakturaOdrzuconaError, FakturyError, KsefError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.faktury import korekta as faktury_korekta
from eliczydlo.faktury import numeracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury.fa3 import buduj_fa3

from eliczydlo.faktury.model import DaneFaktury, DaneKorekty, Podmiot, PodmiotTrzeci, PozycjaFaktury, Sumy
from eliczydlo.jpk import v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests import test_integracja_faktury_kpir as integracja
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_faktury_wizualizacja import _przechwyc_teksty
from tests.test_cli_faktury_offline24 import jdg  # noqa: F401  (fixture JDG na KPiR z remanentem i rachunkiem)

_NS = {"f": "http://crd.gov.pl/wzor/2025/06/25/13775/"}
_XSD_FA3 = Path(db.__file__).parent / "schematy_xsd" / "schemat_FA(3)_v1-0E.xsd"
_XSD_JPK = Path(db.__file__).parent / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"

_NIP_POWIAZANY = "1122003023"
_KSEF_FV1 = "1122003017-20261007-1A2B3C400000-11"
_KSEF_FV2 = "1122003017-20261010-8B7671800000-23"
_KSEF_FK1 = "1122003017-20261019-0C0D0E100000-2A"
_PRZYCZYNA = "Błędna cena na fakturze pierwotnej; zmiana terminu płatności"

_SPRZEDAWCA = Podmiot(
    nip="1122003017",
    nazwa="kowalski.example Jan Kowalski",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Warszawa",
)
_POWIAZANY = Podmiot(
    nip=_NIP_POWIAZANY,
    nazwa="P.P.H.U. „Orion” Anna Zielińska",
    adres_l1="ul. Przykładowa 2",
    adres_l2="84-200 Wejherowo",
)

class _KSeF:
    """Mock KSeF i białej listy: kolejne wysyłki dostają kolejne numery
    KSeF (prawdziwy kształt `TNumerKSeF`, bo korekta wskazuje korygowaną
    fakturę tym numerem i XSD sprawdza jego wzorzec)."""

    def __init__(self, numery: list[str]) -> None:
        self.numery = list(numery)
        self.biezacy = self.numery[0]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sciezka = request.url.path
        if sciezka.endswith("/sessions/online"):
            self.biezacy = self.numery.pop(0)
        if sciezka.endswith(f"/sessions/{integracja._SESSREF}/invoices"):
            return httpx.Response(200, json={"invoices": [{"ksefNumber": self.biezacy}]})
        return integracja._mock_handler(request)


class _KSeFOdrzuca(_KSeF):
    """Mock KSeF, w którym wysyłka o numerze `odrzucona_sesja` (od 1) dostaje od KSeF
    odmowę: status sesji 445 i faktury z kodem `kod_faktury` zamiast numeru KSeF (domyślnie 450,
    błąd semantyki). Pozostałe wysyłki dostają kolejne numery jak w `_KSeF`."""

    def __init__(
        self, numery: list[str], odrzucona_sesja: int, kod_faktury: int = 450,
        extensje: dict[str, str] | None = None,
    ) -> None:
        super().__init__(numery)
        self.odrzucona_sesja = odrzucona_sesja
        self.kod_faktury = kod_faktury
        self.extensje = extensje
        self.liczba_sesji = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sciezka = request.url.path
        if sciezka.endswith("/sessions/online"):
            self.liczba_sesji += 1
        odrzucona = self.liczba_sesji == self.odrzucona_sesja
        if odrzucona and sciezka.endswith(f"/sessions/{integracja._SESSREF}"):
            return httpx.Response(200, json={"status": {"code": 445, "description": "Błąd weryfikacji, brak poprawnych faktur"}})
        if odrzucona and sciezka.endswith(f"/sessions/{integracja._SESSREF}/invoices"):
            status: dict[str, object] = {"code": self.kod_faktury, "description": "Odmowa KSeF", "details": ["Błędne dane"]}
            if self.extensje is not None:
                status["extensions"] = self.extensje
            return httpx.Response(200, json={"invoices": [{"status": status}]})
        return super().__call__(request)

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(
        polaczenie, iban="PL26101000710000000000000042", nazwa_banku="Alior Bank S.A."
    )
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Kowalski",
                "data_urodzenia": "1990-01-01",
                "email": "test@example.com",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
            "jpk": {"kod_urzedu_skarbowego": "0202", "kwota_przychodu_2024": "50000.00"},
        },
    )

def _fv(numer: str, *, nabywca: Podmiot, netto: str, dzien: date, termin: date) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Wejherowo",
        sprzedawca=_SPRZEDAWCA,
        nabywca=nabywca,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Wykonanie dokumentacji przetargowej",
                ilosc=Decimal("1"),
                jm="usł.",
                cena_netto=Decimal(netto),
                stawka_vat="23",
            ),
        ),
        termin_platnosci=termin,
    )

def _wystaw_fv(cfg, conn, client, *, nabywca: Podmiot, netto: str, dzien: date, termin: date, tp: bool):
    return uslugi_faktury.wystaw_i_zaksieguj(
        cfg,
        conn,
        lambda numer: _fv(numer, nabywca=nabywca, netto=netto, dzien=dzien, termin=termin),
        kontekst=kontekst_testowy("korekta"),
        rok=2026,
        nabywca_nip=nabywca.nip,
        srodowisko="test",
        tp=tp,
        http=client,
    )

@pytest.fixture
def ksef():
    mock = _KSeF([_KSEF_FV1, _KSEF_FV2, _KSEF_FK1, "1122003017-20261020-0F0F0F000000-3B"])
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        yield client

@pytest.fixture
def fv2(cfg, conn, ksef):
    """FV/2026/1 (inny nabywca) i FV/2026/2 dla Orion — obie przyjęte w
    KSeF i zaksięgowane, FV/2026/2 z TP."""
    inny = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    _wystaw_fv(cfg, conn, ksef, nabywca=inny, netto="100.00", dzien=date(2026, 10, 7),
               termin=date(2026, 10, 14), tp=False)
    wynik = _wystaw_fv(cfg, conn, ksef, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                       termin=date(2026, 10, 17), tp=True)
    assert wynik.wystawienie.numer == "FV/2026/2"
    assert wynik.wystawienie.nr_ksef == _KSEF_FV2
    return wynik

def _wystaw_fv_art19a(cfg, conn, client):
    """FV/2026/1 dla kontrahenta spoza powiązań: 600,00 zł netto, usługa z art. 19a ust. 5 pkt 4, termin 2026-10-17.
    Wysyłka idzie przez `client` (mock KSeF), więc numer KSeF to pierwszy numer z listy mocka."""
    nabywca = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    return uslugi_faktury.wystaw_i_zaksieguj(
        cfg,
        conn,
        lambda numer: replace(
            _fv(numer, nabywca=nabywca, netto="600.00", dzien=date(2026, 10, 10), termin=date(2026, 10, 17)),
            usluga_art19a_5pkt4=True,
            okres_od=date(2026, 10, 1),
            okres_do=date(2026, 10, 10),
        ),
        kontekst=kontekst_testowy("FV z art. 19a"),
        rok=2026,
        nabywca_nip=nabywca.nip,
        srodowisko="test",
        tp=False,
        http=client,
    )

@pytest.fixture
def fv_art19a(cfg, conn):
    """Przyjęta w KSeF FV/2026/1 z usługą z art. 19a ust. 5 pkt 4 (patrz `_wystaw_fv_art19a`)."""
    with httpx.Client(transport=httpx.MockTransport(_KSeF([_KSEF_FV1, _KSEF_FK1]))) as client:
        wynik = _wystaw_fv_art19a(cfg, conn, client)
        assert wynik.wystawienie.numer == "FV/2026/1"
        yield client

def _koryguj(cfg, conn, client, **zmiany):
    argumenty = dict(
        kontekst=kontekst_testowy("korekta"),
        numer_korygowanej="FV/2026/2",
        nowe_netto={1: Decimal("900.00")},
        przyczyna=_PRZYCZYNA,
        typ_korekty=1,
        data_wystawienia=date(2026, 10, 19),
        termin_platnosci=date(2026, 10, 23),
        srodowisko="test",
        http=client,
    )
    argumenty.update(zmiany)
    # Korekta online idzie do KSeF w dniu wystawienia, więc „dzisiaj” to jej data, chyba że test podaje inaczej.
    argumenty.setdefault("dzisiaj", argumenty["data_wystawienia"])
    return uslugi_faktury.koryguj_i_zaksieguj(cfg, conn, **argumenty)

def _liczba_faktur(conn) -> int:
    return conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0]

# --- Generator XML -------------------------------------------------------

def _dane_korekty(numer: str = "FK/2026/1") -> DaneFaktury:
    przed = _fv("x", nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                termin=date(2026, 10, 17)).pozycje[0]
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 10, 19),
        data_sprzedazy=date(2026, 10, 10),
        miejsce_wystawienia="Wejherowo",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_POWIAZANY,
        tryb_vat="vat",
        pozycje=(replace(przed, stan_przed=True), replace(przed, cena_netto=Decimal("900.00"))),
        termin_platnosci=date(2026, 10, 23),
        rachunek_iban="PL26101000710000000000000042",
        rachunek_bank="Alior Bank S.A.",
        korekta=DaneKorekty(
            przyczyna=_PRZYCZYNA,
            typ=1,
            data_wystawienia_korygowanej=date(2026, 10, 10),
            numer_korygowanej="FV/2026/2",
            nr_ksef_korygowanej=_KSEF_FV2,
            # Brutto korygowanej 600,00 zł netto w 23 % (138,00 zł VAT): należność przed korektą do progu MPP.
            kwota_przed=Decimal("738.00"),
        ),
    )

def test_xml_korekty_przechodzi_xsd_i_ma_roznice_w_naglowku():
    xml = buduj_fa3(_dane_korekty())
    WalidatorXSD(_XSD_FA3).waliduj_lub_wyjatek(xml)

    fa = etree.fromstring(xml).find("f:Fa", _NS)
    assert fa.findtext("f:RodzajFaktury", namespaces=_NS) == "KOR"
    assert fa.findtext("f:PrzyczynaKorekty", namespaces=_NS) == _PRZYCZYNA
    assert fa.findtext("f:TypKorekty", namespaces=_NS) == "1"
    assert fa.findtext("f:DaneFaKorygowanej/f:DataWystFaKorygowanej", namespaces=_NS) == "2026-10-10"
    assert fa.findtext("f:DaneFaKorygowanej/f:NrFaKorygowanej", namespaces=_NS) == "FV/2026/2"
    assert fa.findtext("f:DaneFaKorygowanej/f:NrKSeF", namespaces=_NS) == "1"
    assert fa.findtext("f:DaneFaKorygowanej/f:NrKSeFFaKorygowanej", namespaces=_NS) == _KSEF_FV2
    assert fa.findtext("f:P_13_1", namespaces=_NS) == "300.00"
    assert fa.findtext("f:P_14_1", namespaces=_NS) == "69.00"
    assert fa.findtext("f:P_15", namespaces=_NS) == "369.00"
    assert fa.findtext("f:P_6", namespaces=_NS) == "2026-10-10"
    assert fa.findtext("f:Platnosc/f:TerminPlatnosci/f:Termin", namespaces=_NS) == "2026-10-23"
    assert fa.find("f:TP", _NS) is None  # jak faktura podstawowa: TP tylko w rejestrze VAT

    wiersze = fa.findall("f:FaWiersz", _NS)
    assert [w.findtext("f:NrWierszaFa", namespaces=_NS) for w in wiersze] == ["1", "2"]
    assert [w.findtext("f:P_11", namespaces=_NS) for w in wiersze] == ["600.00", "900.00"]
    assert [w.findtext("f:StanPrzed", namespaces=_NS) for w in wiersze] == ["1", None]

def test_faktura_podstawowa_bez_zmian_rodzaj_vat_i_bez_stanprzed():
    xml = buduj_fa3(_fv("FV/2026/9", nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                        termin=date(2026, 10, 17)))
    WalidatorXSD(_XSD_FA3).waliduj_lub_wyjatek(xml)
    assert b"<RodzajFaktury>VAT</RodzajFaktury>" in xml
    assert b"StanPrzed" not in xml and b"PrzyczynaKorekty" not in xml

def test_korekta_fv_dziedziczy_znaczniki_jst_gv_i_podmiot3():
    """C025#4 (luka r10): korekta FV niesie JST, GV i oba Podmiot3 z korygowanej, bo dotyczy tej samej sprzedaży
    i tego samego odbiorcy. Ręcznie: korekta 600,00 zł netto do 900,00 zł netto (+300,00 zł netto); znaczniki zostają."""
    podmioty = (
        PodmiotTrzeci(rola=8, nip="1234567890", nazwa="Szkoła Podstawowa Testowa"),
        PodmiotTrzeci(rola=10, nip="9876543210", nazwa="Członek Grupy Testowej"),
    )
    korygowana = replace(
        _fv("FV/2026/2", nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10), termin=date(2026, 10, 17)),
        jst=True,
        gv=True,
        podmiot3=podmioty,
    )
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana,
        nr_ksef_korygowanej=_KSEF_FV2,
        nowe_netto={1: Decimal("900.00")},
        przyczyna=_PRZYCZYNA,
        typ_korekty=2,
        data_wystawienia=date(2026, 10, 19),
        termin_platnosci=date(2026, 10, 23),
        okres_obowiazku="2026-10",
    )
    dane = zbuduj("FK/2026/1")
    assert (dane.jst, dane.gv) == (True, True)
    assert dane.podmiot3 == podmioty
    xml = etree.fromstring(buduj_fa3(dane))
    assert xml.find(".//f:Podmiot2/f:JST", _NS).text == "1"
    assert xml.find(".//f:Podmiot2/f:GV", _NS).text == "1"
    assert len(xml.findall(".//f:Podmiot3", _NS)) == 2


def test_model_stan_przed_tylko_w_korekcie():
    pozycja = _dane_korekty().pozycje[0]
    with pytest.raises(ValueError, match="wyłącznie"):
        replace(_dane_korekty(), korekta=None)
    with pytest.raises(ValueError, match="co najmniej jeden wiersz stanu przed"):
        replace(_dane_korekty(), pozycje=(replace(pozycja, stan_przed=False),))
    with pytest.raises(ValueError, match="Przyczyna"):
        replace(_dane_korekty().korekta, przyczyna="  ")

def test_korekta_faktury_sme_niesie_p_19c_z_numerem_ex_i_panstwem():
    # Ręcznie: faktura SME 5 000,00 zł netto, korekta obniża cenę do 4 500,00 zł (TypKorekty=2).
    korygowana = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2027/1",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_POWIAZANY,
        tryb_vat="zwolniony_113",
        zwolnienie_sme_kraj="DE",
        zwolnienie_sme_ex="PL123456EX",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usluga", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("5000.00"), stawka_vat="zw"
            ),
        ),
    )
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana,
        nr_ksef_korygowanej="1122003017-20270310-8B7671800000-23",
        nowe_netto={1: Decimal("4500.00")},
        przyczyna=_PRZYCZYNA,
        typ_korekty=2,
        data_wystawienia=date(2027, 3, 19),
        termin_platnosci=date(2027, 3, 23),
        okres_obowiazku="2027-03",
    )

    korekta = zbuduj("FK/2027/1")

    assert korekta.zwolnienie_sme_kraj == "DE"
    assert korekta.zwolnienie_sme_ex == "PL123456EX"
    xml = buduj_fa3(korekta)
    assert "numer EX PL123456EX, państwo DE".encode("utf-8") in xml
    assert b"<P_19A>" not in xml


def test_korekta_eksportu_0_ex_do_nabywcy_z_ue_niesie_potwierdzenie_wywozu():
    # Ręcznie: eksport 0 EX do nabywcy z UE z potwierdzeniem wywozu, cena 1000,00 zł obniżona do 900,00 zł
    # (TypKorekty=2), więc różnica to -100,00 zł netto i 0,00 zł VAT. Bez przeniesienia flagi korekta
    # wpada w odmowę eksportu, choć pierwotna faktura przeszła.
    nabywca_ue = Podmiot(
        nip="123456789", nazwa="Muster GmbH", adres_l1="Hauptstr. 1", adres_l2="10115 Berlin",
        kod_kraju="DE", rodzaj_id="vat_ue",
    )
    korygowana = DaneFaktury(
        numer="FV/2027/2",
        data_wystawienia=date(2027, 3, 10),
        jst=False,
        gv=False,
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=nabywca_ue,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Towar", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="0 EX"
            ),
        ),
        potwierdzenie_wywozu=True,
    )
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana,
        nr_ksef_korygowanej="1122003017-20270310-8B7671800000-23",
        nowe_netto={1: Decimal("900.00")},
        przyczyna=_PRZYCZYNA,
        typ_korekty=2,
        data_wystawienia=date(2027, 3, 19),
        termin_platnosci=None,
        okres_obowiazku="2027-03",
    )

    korekta = zbuduj("FK/2027/2")

    assert korekta.potwierdzenie_wywozu is True
    assert korekta.sumy_per_stawka()["0 EX"] == (Decimal("-100.00"), Decimal("0.00"))
    buduj_fa3(korekta)


def test_korekta_faktury_z_zalacznikiem_15_rozstrzyga_mpp_po_korekcie():
    # Ręcznie: FV 20000,00 zł netto z załącznika 15, stawka 23%, brutto 24600,00 zł (ponad próg 15000,00 zł).
    # Korekta do 18000,00 zł netto to brutto 22140,00 zł, nadal MPP. Korekta do 10000,00 zł netto to brutto
    # 12300,00 zł, poniżej progu, więc P_18A = 2. Rozstrzyga kwota po korekcie, jak przy ZAL i ROZ.
    korygowana = DaneFaktury(
        numer="FV/2027/3",
        data_wystawienia=date(2027, 3, 10),
        jst=False,
        gv=False,
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_POWIAZANY,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Maszyna", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("20000.00"), stawka_vat="23",
                zalacznik_15=True,
            ),
        ),
    )

    def korekta(nowe: str):
        zbuduj = faktury_korekta.przygotuj_korekte(
            korygowana,
            nr_ksef_korygowanej="1122003017-20270310-8B7671800000-23",
            nowe_netto={1: Decimal(nowe)},
            przyczyna=_PRZYCZYNA,
            typ_korekty=2,
            data_wystawienia=date(2027, 3, 19),
            termin_platnosci=date(2027, 3, 23),
            okres_obowiazku="2027-03",
        )
        return zbuduj("FK/2027/3")

    na_18000 = korekta("18000.00")
    assert na_18000.czy_mpp_obowiazkowy is True
    assert b"<P_18A>1</P_18A>" in buduj_fa3(na_18000)

    na_10000 = korekta("10000.00")
    assert na_10000.czy_mpp_obowiazkowy is False
    assert b"<P_18A>2</P_18A>" in buduj_fa3(na_10000)


def _fv_dwie_pozycje(druga_zalacznik_15: bool) -> DaneFaktury:
    """Faktura FV/2027/4: dwie pozycje po 8000,00 zł netto, stawka 23 %, brutto 9840,00 zł każda, razem 19680,00 zł.
    Pierwsza z załącznika nr 15, druga według argumentu. Nabywca to podatnik, więc próg MPP 15000,00 zł działa."""
    return DaneFaktury(
        numer="FV/2027/4",
        data_wystawienia=date(2027, 3, 10),
        jst=False,
        gv=False,
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_POWIAZANY,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Maszyna", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("8000.00"), stawka_vat="23",
                zalacznik_15=True,
            ),
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="usł.", cena_netto=Decimal("8000.00"), stawka_vat="23",
                zalacznik_15=druga_zalacznik_15,
            ),
        ),
    )


def _przygotuj_korekte_fv(korygowana: DaneFaktury, nowe_netto: dict[int, Decimal], numer: str) -> DaneFaktury:
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana,
        nr_ksef_korygowanej="1122003017-20270310-8B7671800000-23",
        nowe_netto=nowe_netto,
        przyczyna=_PRZYCZYNA,
        typ_korekty=2,
        data_wystawienia=date(2027, 3, 19),
        termin_platnosci=date(2027, 3, 23),
        okres_obowiazku="2027-03",
    )
    return zbuduj(numer)


def test_korekta_fv_p18a_liczy_cala_fakture_po_korekcie():
    # Ręcznie: dwie pozycje z załącznika 15 po 8000,00 zł netto, 23 %: razem 19680,00 zł brutto (ponad 15000,00 zł).
    # Korekta pierwszej do 7000,00 zł netto: (7000 + 8000) × 1,23 = 18450,00 zł, nadal MPP, więc P_18A = 1.
    # Liczenie z samej zmienionej pozycji dałoby 8610,00 zł i P_18A = 2.
    korygowana = _fv_dwie_pozycje(druga_zalacznik_15=True)
    korekta = _przygotuj_korekte_fv(korygowana, {1: Decimal("7000.00")}, "FK/2027/4")
    assert korekta.korekta.kwota_przed == Decimal("19680.00")
    assert korekta.korekta.zalacznik_15_zamowienia is True
    assert korekta.czy_mpp_obowiazkowy is True
    assert b"<P_18A>1</P_18A>" in buduj_fa3(korekta)


def test_korekta_fv_p18a_zbija_cala_fakture_ponizej_progu():
    # Ręcznie: korekta pierwszej pozycji do 4000,00 zł netto: (4000 + 8000) × 1,23 = 14760,00 zł, poniżej progu, P_18A = 2.
    korygowana = _fv_dwie_pozycje(druga_zalacznik_15=True)
    korekta = _przygotuj_korekte_fv(korygowana, {1: Decimal("4000.00")}, "FK/2027/5")
    assert korekta.czy_mpp_obowiazkowy is False
    assert b"<P_18A>2</P_18A>" in buduj_fa3(korekta)


def test_korekta_fv_pozycji_spoza_zalacznika_na_fakturze_mpp_p18a_1():
    # Ręcznie: pierwsza pozycja z załącznika 15 (9840,00 zł brutto), druga spoza (9840,00 zł). Razem 19680,00 zł.
    # Korekta drugiej do 7000,00 zł netto: 9840,00 + 8610,00 = 18450,00 zł, nadal MPP, P_18A = 1.
    korygowana = _fv_dwie_pozycje(druga_zalacznik_15=False)
    korekta = _przygotuj_korekte_fv(korygowana, {2: Decimal("7000.00")}, "FK/2027/6")
    assert korekta.korekta.zalacznik_15_zamowienia is True
    assert korekta.czy_mpp_obowiazkowy is True
    assert b"<P_18A>1</P_18A>" in buduj_fa3(korekta)


def test_stan_po_korekcie_bierze_sumy_sprzed_plus_roznica_gdy_zapisane():
    # Ręcznie: faktura z sumami zapisanymi w XML (`regula_sum = 1`): 1000,00 zł netto, 23 % (VAT 230,00 zł, brutto 1230,00 zł).
    # Korekta obniża pozycję do 900,00 zł netto: różnica −100,00 zł netto, −23,00 zł VAT, −123,00 zł brutto.
    # Stan po korekcie to 900,00 / 207,00 / 1107,00 zł. Dekret bierze kwoty stąd, więc suma sprzed korekty byłaby błędem.
    sprzed = Sumy(
        per_stawka={"23": (Decimal("1000.00"), Decimal("230.00"), Decimal("1230.00"))},
        netto=Decimal("1000.00"),
        vat=Decimal("230.00"),
        brutto=Decimal("1230.00"),
        mpp_obowiazkowy=False,
        mpp_obowiazkowy_opis="mechanizm podzielonej płatności nieobowiązkowy",
    )
    korygowana = replace(
        _fv("FV/2027/7", nabywca=_POWIAZANY, netto="1000.00", dzien=date(2027, 3, 10), termin=date(2027, 3, 23)),
        sumy_zapisane=sprzed,
    )
    korekta = _przygotuj_korekte_fv(korygowana, {1: Decimal("900.00")}, "FK/2027/7")
    stan = faktury_korekta.stan_po_korekcie(korygowana, korekta, (1,))
    assert (stan.netto, stan.vat, stan.brutto) == (Decimal("900.00"), Decimal("207.00"), Decimal("1107.00"))


def test_odtworzenie_korekty_p18a_z_naleznosci_i_flagi_faktury_korygowanej():
    # Ręcznie: korekta drugiej pozycji spoza załącznika 15 do 7000,00 zł netto, P_18A = 1 (18450,00 zł). Należność
    # faktury korygowanej (19680,00 zł) i flaga załącznika 15 idą z faktury korygowanej, nie z XML korekty.
    korygowana = _fv_dwie_pozycje(druga_zalacznik_15=False)
    dane = _przygotuj_korekte_fv(korygowana, {2: Decimal("7000.00")}, "FK/2027/8")
    xml = buduj_fa3(dane)
    assert b"<P_18A>1</P_18A>" in xml
    odtworzone = faktury_odtworz.dane_z_fa3(
        xml,
        zalacznik_15_wierszy=(False, False),
        usluga_budowlana=False,
        naleznosc_korygowanej=korygowana.brutto,
        zalacznik_15_korygowanej=True,
    )
    assert odtworzone.korekta == dane.korekta
    faktury_odtworz.sprawdz_odtworzenie(odtworzone, xml)


def test_odtworzenie_xml_korekty_bajt_w_bajt():
    dane = _dane_korekty()
    xml = buduj_fa3(dane)
    odtworzone = faktury_odtworz.dane_z_fa3(
        xml,
        zalacznik_15_wierszy=(False, False),
        usluga_budowlana=False,
        rachunek_iban=dane.rachunek_iban,
        rachunek_bank=dane.rachunek_bank,
        naleznosc_korygowanej=Decimal("738.00"),
    )
    assert odtworzone.korekta == dane.korekta
    assert [p.stan_przed for p in odtworzone.pozycje] == [True, False]
    faktury_odtworz.sprawdz_odtworzenie(odtworzone, xml)

# --- Numeracja FK ----------------------------------------------------------

def test_numeracja_fk_osobna_seria_ciagla_w_roku(conn):
    fv1 = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (fv1.id,))
    fk1 = numeracja.zarezerwuj_numer(conn, 2026, "FK", koryguje_fakture_id=fv1.id, typ_korekty=1)
    assert (fv1.numer, fk1.numer) == ("FV/2026/1", "FK/2026/1")

    # Szkic FK nie blokuje serii FV i odwrotnie — każda seria ma swoje numery.
    fv2 = numeracja.zarezerwuj_numer(conn, 2026)
    assert fv2.numer == "FV/2026/2"
    with pytest.raises(numeracja.FakturyError, match="FK/2026/1"):
        numeracja.zarezerwuj_numer(conn, 2026, "FK", koryguje_fakture_id=fv1.id, typ_korekty=1)
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") == fk1
    assert numeracja.niedokonczony_szkic(conn, 2026) == fv2

    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE id = ?", (fk1.id,))
    fk2 = numeracja.zarezerwuj_numer(conn, 2026, "FK", koryguje_fakture_id=fv1.id, typ_korekty=2)
    assert fk2.numer == "FK/2026/2"
    fk_2027 = numeracja.zarezerwuj_numer(conn, 2027, "FK", koryguje_fakture_id=fv1.id, typ_korekty=1)
    assert fk_2027.numer == "FK/2027/1"

def test_numeracja_fk_wymaga_wskazania_korygowanej(conn):
    with pytest.raises(ValueError, match="FK wymaga"):
        numeracja.zarezerwuj_numer(conn, 2026, "FK")
    with pytest.raises(ValueError, match="FV nie może"):
        numeracja.zarezerwuj_numer(conn, 2026, koryguje_fakture_id=1, typ_korekty=1)
    assert _liczba_faktur(conn) == 0

def test_unique_serii_fv_nadal_trzyma(conn):
    numeracja.zarezerwuj_numer(conn, 2026)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        conn.execute(
            "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku) VALUES ('FV/2026/1b', 2026, 1)"
        )

# --- Pełna ścieżka: KSeF (mock), KPiR, rejestr VAT, JPK, PDF -------------

def test_korekta_fv_2026_2_pierwsze_uzycie(cfg, conn, ksef, fv2, monkeypatch):
    teksty_pdf = _przechwyc_teksty(monkeypatch)
    wynik = _koryguj(cfg, conn, ksef)

    w = wynik.wystawienie
    assert (w.numer, w.status, w.nr_ksef) == ("FK/2026/1", "przyjeta", _KSEF_FK1)
    assert (wynik.dane.netto, wynik.dane.vat, wynik.dane.brutto) == (
        Decimal("300.00"), Decimal("69.00"), Decimal("369.00")
    )

    conn.row_factory = sqlite3.Row
    fk = conn.execute("SELECT * FROM faktura_sprzedazy WHERE id = ?", (w.faktura_id,)).fetchone()
    assert (fk["seria"], fk["koryguje_fakture_id"], fk["typ_korekty"]) == (
        "FK", fv2.wystawienie.faktura_id, 1
    )
    assert (fk["netto"], fk["vat"], fk["brutto"]) == ("300.00", "69.00", "369.00")
    assert fk["rachunek_bankowy_iban"] == "PL26101000710000000000000042"

    # XML w pliku: XSD i treść korekty.
    xml = w.sciezka_xml.read_bytes()
    WalidatorXSD(_XSD_FA3).waliduj_lub_wyjatek(xml)
    assert b"<RodzajFaktury>KOR</RodzajFaktury>" in xml
    assert f"<NrKSeFFaKorygowanej>{_KSEF_FV2}</NrKSeFFaKorygowanej>".encode() in xml
    assert b"<TerminPlatnosci><Termin>2026-10-23</Termin></TerminPlatnosci>" in xml
    assert b"<RachunekBankowy><NrRB>PL26101000710000000000000042</NrRB>" in xml

    # KPiR: różnica przychodu w miesiącu faktury pierwotnej (TypKorekty=1),
    # data zdarzenia = data wystawienia korekty.
    kpir = conn.execute(
        "SELECT * FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        (w.faktura_id,),
    ).fetchone()
    assert kpir["id"] == wynik.kpir_wpis_id
    assert kpir["miesiac"] == "2026-10"
    assert kpir["data_zdarzenia"] == "2026-10-19"
    assert kpir["kol3_nr_ksef"] == _KSEF_FK1
    assert kpir["kol8_opis"] == "Korekta FK/2026/1 do FV/2026/2"
    assert (kpir["kol9_wartosc_sprzedanych_towarow"], kpir["kol11_razem_przychod"]) == ("300.00", "300.00")
    assert kpir["kol5_id_podatkowy_kraj"] == f"PL{_NIP_POWIAZANY}"

    # Rejestr VAT: różnice, TP przejęte z FV/2026/2, okres faktury pierwotnej.
    rv = conn.execute(
        "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (w.faktura_id,)
    ).fetchone()
    assert rv["id"] == wynik.rejestr_vat_id
    assert (rv["okres"], rv["k_19"], rv["k_20"], rv["tp"]) == ("2026-10", "300.00", "69.00", 1)
    assert (rv["dowod_sprzedazy"], rv["nr_ksef"], rv["data_wystawienia"]) == (
        "FK/2026/1", _KSEF_FK1, "2026-10-19"
    )

    # Dziennik zdarzeń.
    wpis = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_korygujaca_zaksiegowana'"
    ).fetchone()
    assert wpis is not None and '"koryguje": "FV/2026/2"' in wpis["dane_po"]

    # PDF: powstał, z tytułem, fakturą korygowaną, przyczyną i nowym terminem.
    assert wynik.sciezka_pdf.is_file() and wynik.sciezka_pdf.read_bytes().startswith(b"%PDF-")
    for oczekiwany in ("FAKTURA KORYGUJĄCA", "FK/2026/1", "FV/2026/2", _KSEF_FV2, "Nowy termin",
                       "przed korektą", "po korekcie", "Różnica", "DO DOPŁATY", "369,00"):
        assert any(oczekiwany in t for t in teksty_pdf), oczekiwany
    assert any(_PRZYCZYNA[:20] in t for t in teksty_pdf)

    # Odtworzenie z bazy bajt w bajt i odświeżenie PDF tą samą drogą co FV.
    dane = faktury_odtworz.odtworz_z_bazy(conn, w.faktura_id)
    faktury_odtworz.sprawdz_odtworzenie(dane, xml)
    odswiezenie = uslugi_faktury.odswiez_wizualizacje(cfg, conn, w.faktura_id)
    assert odswiezenie.zapisano and odswiezenie.powod_odmowy is None

    # Faktura i korekta nie zostały na liście niezaksięgowanych.
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []

def test_korekta_fv_odtwarza_sie_z_bazy_bajt_w_bajt(cfg, conn, ksef, fv2):
    # Ręcznie: FV/2026/2 na 600,00 zł netto, brutto 738,00 zł. Korekta do 900,00 zł netto: P_18A = 2 (1107,00 zł brutto).
    # Odtworzenie z bazy bierze należność 738,00 zł z FV/2026/2 i musi dać XML bajt w bajt.
    wynik = _koryguj(cfg, conn, ksef)
    dane = faktury_odtworz.odtworz_z_bazy(conn, wynik.wystawienie.faktura_id)
    assert dane.korekta.kwota_przed == Decimal("738.00")
    faktury_odtworz.sprawdz_odtworzenie(dane, wynik.wystawienie.sciezka_xml.read_bytes())


def test_korekta_pozycji_2_zmienia_tylko_pozycje_2_stawki_8_procent():
    # Ręcznie: FV/2026/2 ma dwie pozycje. Poz. 1: 1000,00 zł netto, 23 % (VAT 230,00 zł). Poz. 2: 500,00 zł netto,
    # 8 % (VAT 40,00 zł). Korekta TypKorekty=2 obniża tylko poz. 2 do 400,00 zł netto: −0,00 na poz. 1, −100,00 zł
    # netto na poz. 2 i −8,00 zł VAT (8 % z 100,00). W stanie po korekcie poz. 1 zostaje 1000,00 zł przy 23 %,
    # a poz. 2 ma 400,00 zł netto przy 8 % (VAT 32,00 zł). Test pada, gdy korekta wyliczy lp inaczej.
    dwie_pozycje = (
        PozycjaFaktury(nazwa="Dokumentacja", ilosc=Decimal("1"), jm="usł.", cena_netto=Decimal("1000.00"),
                       stawka_vat="23"),
        PozycjaFaktury(nazwa="Szkolenie", ilosc=Decimal("1"), jm="usł.", cena_netto=Decimal("500.00"),
                       stawka_vat="8"),
    )
    korygowana = replace(
        _fv("FV/2026/2", nabywca=_POWIAZANY, netto="1000.00", dzien=date(2026, 10, 10), termin=date(2026, 10, 17)),
        pozycje=dwie_pozycje,
    )
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana, nr_ksef_korygowanej=_KSEF_FV2, nowe_netto={2: Decimal("400.00")}, przyczyna=_PRZYCZYNA,
        typ_korekty=2, data_wystawienia=date(2026, 10, 19), termin_platnosci=None, okres_obowiazku="2026-10",
    )
    korekta = zbuduj("FK/2026/1")
    assert len(korekta.pozycje) == 2  # jedna zmieniona pozycja = wiersz przed i wiersz po

    po = faktury_korekta.stan_po_korekcie(korygowana, korekta, (2,))
    assert [p.wartosc_netto for p in po.pozycje] == [Decimal("1000.00"), Decimal("400.00")]
    assert [p.stawka_vat for p in po.pozycje] == ["23", "8"]


def test_korekta_typ_2_w_innym_miesiacu_ksieguje_sie_w_miesiacu_korekty(cfg, conn):
    """Ręcznie: FV/2026/1 z 10.09.2026 na 600,00 zł netto (VAT 138,00). Korekta TypKorekty=2 z 19.10.2026
    obniża ją do 500,00 zł netto (VAT 115,00): różnica -100,00 zł netto i -23,00 zł VAT (23 %).
    Skutek idzie w miesiącu wystawienia korekty: KPiR 2026-10 (data zdarzenia 19.10), rejestr VAT i JPK_V7M
    za 2026-10. Wrzesień zostaje bez zmian: rejestr VAT faktury 600,00 / 138,00 w okresie 2026-09 i JPK za
    2026-09 bez korekty. Miesiące są różne, więc zamiana typów 1 i 2 zmienia wynik i test to wychwyci."""
    with httpx.Client(transport=httpx.MockTransport(_KSeF([_KSEF_FV1, _KSEF_FK1]))) as client:
        nabywca = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
        fv = _wystaw_fv(cfg, conn, client, nabywca=nabywca, netto="600.00", dzien=date(2026, 9, 10),
                        termin=date(2026, 9, 17), tp=False).wystawienie
        assert fv.numer == "FV/2026/1"

        kor = _koryguj(cfg, conn, client, numer_korygowanej="FV/2026/1", typ_korekty=2,
                       nowe_netto={1: Decimal("500.00")})
        assert kor.wystawienie.numer == "FK/2026/1"
        assert (kor.dane.netto, kor.dane.vat) == (Decimal("-100.00"), Decimal("-23.00"))

    conn.row_factory = sqlite3.Row
    kpir = conn.execute(
        "SELECT miesiac, data_zdarzenia, kol11_razem_przychod FROM kpir_wpis WHERE id = ?",
        (kor.kpir_wpis_id,),
    ).fetchone()
    assert (kpir["miesiac"], kpir["data_zdarzenia"], kpir["kol11_razem_przychod"]) == ("2026-10", "2026-10-19", "-100.00")
    rv_kor = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE id = ?", (kor.rejestr_vat_id,)
    ).fetchone()
    assert (rv_kor["okres"], rv_kor["k_19"], rv_kor["k_20"]) == ("2026-10", "-100.00", "-23.00")
    rv_fv = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (fv.faktura_id,)
    ).fetchone()
    assert (rv_fv["okres"], rv_fv["k_19"], rv_fv["k_20"]) == ("2026-09", "600.00", "138.00")

    def wiersze_jpk(okres: str) -> dict[str, tuple[str | None, str | None]]:
        xml = v7m.generuj(conn, cfg, okres).sciezka_xml.read_bytes()
        WalidatorXSD(_XSD_JPK).waliduj_lub_wyjatek(xml)
        korzen = etree.fromstring(xml)
        ns = {"j": korzen.nsmap[None]}
        return {
            w.findtext("j:DowodSprzedazy", namespaces=ns): (
                w.findtext("j:K_19", namespaces=ns),
                w.findtext("j:K_20", namespaces=ns),
            )
            for w in korzen.iterfind(".//j:SprzedazWiersz", ns)
        }

    assert wiersze_jpk("2026-10") == {"FK/2026/1": ("-100.00", "-23.00")}
    assert wiersze_jpk("2026-09") == {"FV/2026/1": ("600.00", "138.00")}


def test_jpk_v7m_z_korekta_przechodzi_xsd(cfg, conn, ksef, fv2):
    _koryguj(cfg, conn, ksef)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, "2026-10")
    xml = wynik.sciezka_xml.read_bytes()
    WalidatorXSD(_XSD_JPK).waliduj_lub_wyjatek(xml)

    korzen = etree.fromstring(xml)
    ns = {"j": korzen.nsmap[None]}
    wiersze = {
        w.findtext("j:DowodSprzedazy", namespaces=ns): w for w in korzen.iterfind(".//j:SprzedazWiersz", ns)
    }
    fk = wiersze["FK/2026/1"]
    assert fk.findtext("j:K_19", namespaces=ns) == "300.00"
    assert fk.findtext("j:K_20", namespaces=ns) == "69.00"
    assert fk.findtext("j:TP", namespaces=ns) == "1"
    assert fk.findtext("j:NrKSeF", namespaces=ns) == _KSEF_FK1
    assert fk.findtext("j:DataSprzedazy", namespaces=ns) == "2026-10-10"
    # Deklaracja: 100 + 600 + 300 netto, 23 + 138 + 69 VAT.
    assert korzen.findtext(".//j:P_19", namespaces=ns) == "1000"
    assert korzen.findtext(".//j:P_20", namespaces=ns) == "230"

    # Uzgodnienie KPiR <-> JPK: wpis KPiR korekty i jej wiersz rejestru
    # spotykają się po `faktura_sprzedazy_id`, w tym samym okresie.
    from eliczydlo.jpk import uzgodnienie

    raport = uzgodnienie.uzgodnij(conn, "2026-10")
    assert raport.suma_kpir_kol9 == raport.suma_jpk_netto_sprzedaz == Decimal("1000.00")
    assert raport.roznica_niewyjasniona == 0 and raport.wyjasnienia == ()

def test_dokonczenie_przerwanej_korekty_ksieguje_ja_jak_korekte(cfg, conn, ksef, fv2, monkeypatch):
    def wybuchnij(*_a, **_k):
        raise RuntimeError("awaria po wysyłce")

    monkeypatch.setattr(uslugi_faktury.rv_model, "zasilanie_sprzedaz", wybuchnij)
    przerwana = _koryguj(cfg, conn, ksef)
    monkeypatch.undo()
    # Awaria po wysyłce wraca wynikiem z numerem KSeF, a zapis KPiR i rejestru VAT się wycofuje (reguła 8).
    assert przerwana.nie_dokonczono is not None and "awaria po wysyłce" in przerwana.nie_dokonczono
    assert przerwana.kpir_wpis_id is None and przerwana.rejestr_vat_id is None

    [brak] = uslugi_faktury.niezaksiegowane(cfg, conn)
    assert brak.numer == "FK/2026/1" and brak.brak_kpir and brak.brak_rejestru_vat

    wynik = uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, brak.faktura_id, kontekst=kontekst_testowy("dokończ"))
    conn.row_factory = sqlite3.Row
    kpir = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()
    assert (kpir["kol8_opis"], kpir["miesiac"], kpir["kol9_wartosc_sprzedanych_towarow"]) == (
        "Korekta FK/2026/1 do FV/2026/2", "2026-10", "300.00"
    )
    rv = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE id = ?", (wynik.rejestr_vat_id,)).fetchone()
    assert (rv["k_19"], rv["k_20"], rv["tp"]) == ("300.00", "69.00", 1)

# --- Odmowy przed rezerwacją numeru (reguła 8) ---------------------------

@pytest.mark.parametrize(
    ("zmiany", "komunikat"),
    [
        ({"numer_korygowanej": "FV/2026/99"}, "Nie ma faktury"),
        ({"typ_korekty": 3}, "TypKorekty=3"),
        ({"przyczyna": "  "}, "przyczynę"),
        ({"nowe_netto": {}}, "co najmniej jedną pozycję"),
        ({"nowe_netto": {2: Decimal("900.00")}}, "nie ma pozycji 2"),
        ({"nowe_netto": {1: Decimal("600.00")}}, "nie ma czego korygować"),
        ({"nowe_netto": {1: Decimal("900.001")}}, "dwoma miejscami"),
        ({"nowe_netto": {1: Decimal("500.00")}}, "Użyj TypKorekty=2"),
        ({"data_wystawienia": date(2026, 10, 9)}, "wcześniejsza"),
        ({"termin_platnosci": date(2026, 10, 18)}, "Termin płatności"),
        (
            {
                "data_wystawienia": date(2026, 11, 2), "termin_platnosci": date(2026, 11, 20),
                "przyczyna_od_wystawienia": True,
            },
            "z innego miesiąca",
        ),
    ],
)
def test_odmowy_nie_rezerwuja_numeru(cfg, conn, ksef, fv2, zmiany, komunikat):
    przed = _liczba_faktur(conn)
    with pytest.raises(FakturyError, match=komunikat):
        _koryguj(cfg, conn, ksef, **zmiany)
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None

def test_odmowa_dla_faktury_nieprzyjetej_w_ksef(cfg, conn, ksef, fv2):
    conn.execute("UPDATE faktura_sprzedazy SET status = 'offline' WHERE numer = 'FV/2026/2'")
    with pytest.raises(FakturyError, match="przyjętą w KSeF"):
        _koryguj(cfg, conn, ksef)
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


def test_korekta_faktury_odrzuconej_przez_ksef_odmawia_przed_numerem(cfg, conn):
    """Reguła 8 z mockiem KSeF: KSeF odrzuca drugą wysyłkę (FV/2026/2) statusem 450 zamiast
    numeru KSeF. Status `odrzucona` zapisuje sama wysyłka, a korekta takiej faktury odmawia
    PRZED rezerwacją numeru FK i bez wpisu w bazie."""
    inny = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    mock = _KSeFOdrzuca([_KSEF_FV1, _KSEF_FV2, _KSEF_FK1], odrzucona_sesja=2)
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        _wystaw_fv(cfg, conn, client, nabywca=inny, netto="100.00", dzien=date(2026, 10, 7),
                   termin=date(2026, 10, 14), tp=False)
        with pytest.raises(FakturaOdrzuconaError):
            _wystaw_fv(cfg, conn, client, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                       termin=date(2026, 10, 17), tp=True)
        status = conn.execute("SELECT status FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'").fetchone()[0]
        assert status == "odrzucona"

        przed = _liczba_faktur(conn)
        with pytest.raises(FakturyError, match="przyjętą w KSeF"):
            _koryguj(cfg, conn, client)
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None

def test_odrzucona_korekta_domykana_przez_nastepna_korekte_a_nie_zastepcza_fv(cfg, conn, monkeypatch):
    """C202#7: korekta FK/2026/1 odrzucona przez KSeF (450) zostaje na liście `odrzucone` jako do załatwienia, dopóki nie
    przyjdzie kolejna korekta tej samej faktury. Wtedy lista ma pokazać domknięcie, a zastępcza z serii FV jest odmawiana
    z podpowiedzią `faktury koryguj`, a nie `--zastepuje`. Ręcznie: FV/2026/2 na 600,00 zł netto, korekta do 900,00 zł
    netto (+300,00 zł netto, +69,00 zł VAT)."""
    inny = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    mock = _KSeFOdrzuca([_KSEF_FV1, _KSEF_FV2, _KSEF_FK1, "1122003017-20261020-0F0F0F000000-3B"], odrzucona_sesja=3)
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        _wystaw_fv(cfg, conn, client, nabywca=inny, netto="100.00", dzien=date(2026, 10, 7),
                   termin=date(2026, 10, 14), tp=False)
        _wystaw_fv(cfg, conn, client, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                   termin=date(2026, 10, 17), tp=True)
        with pytest.raises(FakturaOdrzuconaError):
            _koryguj(cfg, conn, client, nowe_netto={1: Decimal("900.00")})
        odrzucona_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FK/2026/1'").fetchone()[0]
        assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (odrzucona_id,)).fetchone()[0] == "odrzucona"

        lista = [f for f in uslugi_faktury.odrzucone(conn) if f.numer == "FK/2026/1"]
        assert len(lista) == 1 and lista[0].seria == "FK" and lista[0].do_zalatwienia is True

        _koryguj(cfg, conn, client, nowe_netto={1: Decimal("900.00")}, data_wystawienia=date(2026, 10, 20),
                 termin_platnosci=date(2026, 10, 23))

    po = [f for f in uslugi_faktury.odrzucone(conn) if f.numer == "FK/2026/1"]
    assert po[0].zastapiona_przez == "FK/2026/2"
    assert po[0].do_zalatwienia is False
    with pytest.raises(FakturyError, match="faktury koryguj") as blad:
        faktury_wystaw.wystaw(
            cfg, conn, lambda numer: _fv(numer, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 20),
                                         termin=date(2026, 10, 23)),
            rok=2026, nabywca_nip=_POWIAZANY.nip, tryb="offline", srodowisko="test",
            zastepuje_fakture_id=odrzucona_id,
        )
    assert blad.value.kod == "faktury.zastepcza_innej_serii"


@pytest.mark.parametrize("kod_faktury", [440, 500, 550])
def test_odmowa_bez_tresci_ksef_zostawia_probe_otwarta(cfg, conn, kod_faktury):
    """440 to duplikat (`originalKsefNumber`: faktura mogła już wejść), 500 i 550 to błąd
    po stronie KSeF. Żaden z tych kodów nie mówi „nie”, więc faktura nie dostaje statusu
    `odrzucona`: zostaje próba bez wyniku i zastępcza jest odmawiana. Druga wysyłka tej
    samej sprzedaży to duplikat w rejestrze krajowym."""
    inny = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    mock = _KSeFOdrzuca([_KSEF_FV1, _KSEF_FV2, _KSEF_FK1], odrzucona_sesja=2, kod_faktury=kod_faktury)
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        _wystaw_fv(cfg, conn, client, nabywca=inny, netto="100.00", dzien=date(2026, 10, 7),
                   termin=date(2026, 10, 14), tp=False)
        with pytest.raises(KsefError, match="zakończona niepowodzeniem"):
            _wystaw_fv(cfg, conn, client, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                       termin=date(2026, 10, 17), tp=True)
        faktura_id, status = conn.execute(
            "SELECT id, status FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'"
        ).fetchone()
        assert status != "odrzucona"
        assert conn.execute(
            "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL",
            (faktura_id,),
        ).fetchone()[0] == 1

        przed = _liczba_faktur(conn)
        # Odmowa przychodzi od otwartej próby (`odmow_gdy_otwarta`), a nie od innej operacji na szkicu: ta
        # radziłaby ponowić wysyłkę, której przy otwartej próbie i tak nie wolno.
        with pytest.raises(KsefError) as blad:
            faktury_wystaw.wystaw(
                cfg, conn, lambda numer: _fv(numer, nabywca=_POWIAZANY, netto="600.00",
                                            dzien=date(2026, 10, 10), termin=date(2026, 10, 17)),
                rok=2026, nabywca_nip=_POWIAZANY.nip, tryb="online", srodowisko="test",
                zastepuje_fakture_id=faktura_id, http=client,
            )
        assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"

        # Próba zamknięta jako „nie doszła”: szkic nadal wznawia się tylko tą samą operacją.
        conn.execute(
            "UPDATE proba_wysylki_ksef SET zakonczono_ts = rozpoczeto_ts, wynik = 'blad' WHERE faktura_id = ?",
            (faktura_id,),
        )
        conn.commit()
        with pytest.raises(FakturyError) as inna:
            faktury_wystaw.wystaw(
                cfg, conn, lambda numer: _fv(numer, nabywca=_POWIAZANY, netto="600.00",
                                            dzien=date(2026, 10, 10), termin=date(2026, 10, 17)),
                rok=2026, nabywca_nip=_POWIAZANY.nip, tryb="online", srodowisko="test",
                zastepuje_fakture_id=faktura_id, http=client,
            )
        assert inna.value.kod == "faktury.szkic_po_probie_inna_operacja"
    assert _liczba_faktur(conn) == przed


def test_440_z_originalKsefNumber_proponuje_rozstrzygniecie_tym_numerem(cfg, conn):
    """KSeF uznał wysyłkę za duplikat (440) i podał numer faktury, która już jest w KSeF. Program nie
    rozstrzyga próby sam: to może być cudza faktura o tym samym numerze. Podaje numer w komunikacie jako
    propozycję ręcznego rozstrzygnięcia, a próba zostaje otwarta bez wyniku."""
    inny = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    mock = _KSeFOdrzuca(
        [_KSEF_FV1, _KSEF_FV2, _KSEF_FK1], odrzucona_sesja=2, kod_faktury=440,
        extensje={"originalKsefNumber": "KSEF-ORYG-9"},
    )
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        _wystaw_fv(cfg, conn, client, nabywca=inny, netto="100.00", dzien=date(2026, 10, 7),
                   termin=date(2026, 10, 14), tp=False)
        with pytest.raises(KsefError) as blad:
            _wystaw_fv(cfg, conn, client, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                       termin=date(2026, 10, 17), tp=True)

    assert blad.value.kod == "ksef.duplikat_w_ksef"
    assert "KSEF-ORYG-9" in str(blad.value)
    assert "rozstrzygnij-recznie --proba" in str(blad.value)
    faktura_id, status = conn.execute(
        "SELECT id, status FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'"
    ).fetchone()
    assert status != "odrzucona"
    assert conn.execute(
        "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL",
        (faktura_id,),
    ).fetchone()[0] == 1

def test_odmowa_drugiej_korekty_i_korekty_korekty(cfg, conn, ksef, fv2):
    _koryguj(cfg, conn, ksef)
    przed = _liczba_faktur(conn)
    with pytest.raises(FakturyError, match="ma już korektę FK/2026/1"):
        _koryguj(cfg, conn, ksef, nowe_netto={1: Decimal("950.00")})
    with pytest.raises(FakturyError, match="Korekty korekty"):
        _koryguj(cfg, conn, ksef, numer_korygowanej="FK/2026/1")
    assert _liczba_faktur(conn) == przed

def test_odmowa_gdy_miesiac_korekty_zamkniety(cfg, conn, ksef, fv2):
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-10")
    with pytest.raises(FakturyError, match="2026-10.*zamknięty"):
        _koryguj(cfg, conn, ksef)
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None

# Tekst odmowy z `uslugi.faktury` (korekta, JPK za okres wiersza złożony albo wysłany bez wyniku).
_ODMOWA_ZLOZONEGO_JPK = "JPK obejmujący okres 2026-10 jest złożony albo wysłany bez znanego wyniku"


def _odmowa_zlozonego_jpk(cfg, conn, ksef) -> None:
    with pytest.raises(FakturyError, match=_ODMOWA_ZLOZONEGO_JPK) as blad:
        _koryguj(cfg, conn, ksef)
    assert blad.value.kod == "faktury.korekta_niedozwolona"


def test_odmowa_gdy_jpk_okresu_wyslany(cfg, conn, ksef, fv2):
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    v7m.generuj(conn, cfg, "2026-10")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES ('2026-10', 'dane_autoryzujace', 'prod', 'przetworzone')"
    )
    _odmowa_zlozonego_jpk(cfg, conn, ksef)

def test_wysylka_jpk_na_bramke_testowa_nie_blokuje_korekty(cfg, conn, ksef, fv2):
    """Wysyłka testowa nie jest złożeniem (jak w `v_zlozenie`, migracja 0042)."""
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    v7m.generuj(conn, cfg, "2026-10")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES ('2026-10', 'dane_autoryzujace', 'test', 'przetworzone')"
    )
    _koryguj(cfg, conn, ksef)

def _wysylka_jpk_v7k(conn, okres: str, status: str) -> None:
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES (?, 1, 'v7k.xml')", (okres,)
    )
    conn.execute(
        "INSERT INTO jpk_v7k_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES (?, 'dane_autoryzujace', 'prod', ?)",
        (okres, status),
    )

def test_odmowa_gdy_jpk_v7k_miesiaca_korekty_wyslany(cfg, conn, ksef, fv2):
    """Korekta FV/2026/2 z 600,00 zł na 900,00 zł netto dodaje 300,00 zł netto i 69,00 zł VAT (23 %) do
    października. Wysłany JPK_V7K za 2026-10 nie może dostać takiej zmiany bez korekty pliku."""
    przed = _liczba_faktur(conn)
    _wysylka_jpk_v7k(conn, "2026-10", "przetworzone")
    _odmowa_zlozonego_jpk(cfg, conn, ksef)
    assert _liczba_faktur(conn) == przed

def test_odmowa_gdy_jpk_v7k_kwartalu_zlozony_w_koncu_kwartalu(cfg, conn, ksef, fv2):
    """Deklaracja kwartalna siedzi w pliku za ostatni miesiąc kwartału. Plik za 2026-12 sumuje
    październik (IV kwartał 2026), więc blokuje korektę z 2026-10 tak samo jak plik za 2026-10."""
    _wysylka_jpk_v7k(conn, "2026-12", "przetworzone")
    _odmowa_zlozonego_jpk(cfg, conn, ksef)

def test_odmowa_gdy_reczne_zlozenie_jpk_v7m_okresu(cfg, conn, ksef, fv2):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-10", zlozono="2026-11-25", status="przyjete"
    )
    _odmowa_zlozonego_jpk(cfg, conn, ksef)

def test_odmowa_gdy_reczne_zlozenie_jpk_v7k_okresu(cfg, conn, ksef, fv2):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", okres="2026-10", zlozono="2026-11-25", status="przyjete"
    )
    _odmowa_zlozonego_jpk(cfg, conn, ksef)

def test_odrzucone_zlozenie_jpk_nie_blokuje_korekty(cfg, conn, ksef, fv2):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-10", zlozono="2026-11-25", status="odrzucone"
    )
    _koryguj(cfg, conn, ksef)


def _odmowa_zlozonego_jpk_z_droga(cfg, conn, ksef, *, komunikat: str = _ODMOWA_ZLOZONEGO_JPK, **zmiany) -> None:
    """Odmowa przy złożonym JPK podaje drogę przez KSeF poza programem i numer spoza serii FK, a nic nie wystawia."""
    przed = _liczba_faktur(conn)
    with pytest.raises(FakturyError, match=komunikat) as blad:
        _koryguj(cfg, conn, ksef, **zmiany)
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "w KSeF poza programem" in str(blad.value)
    assert "spoza serii FK" in str(blad.value)
    assert _liczba_faktur(conn) == przed


def test_odmowa_zlozonego_jpk_typ_1_podaje_droge_przez_ksef(cfg, conn, ksef, fv2):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-10", zlozono="2026-11-25", status="przyjete"
    )
    _odmowa_zlozonego_jpk_z_droga(
        cfg, conn, ksef, typ_korekty=1, data_wystawienia=date(2026, 10, 19), termin_platnosci=date(2026, 10, 23),
        przyczyna_od_wystawienia=True,
    )


def test_odmowa_zlozonego_jpk_typ_2_od_wystawienia_podaje_droge_przez_ksef(cfg, conn, ksef, fv2):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-10", zlozono="2026-11-25", status="przyjete"
    )
    _odmowa_zlozonego_jpk_z_droga(
        cfg, conn, ksef, komunikat="program nie ujmie", typ_korekty=2, data_wystawienia=date(2026, 11, 5),
        termin_platnosci=date(2026, 11, 12), przyczyna_od_wystawienia=True,
    )


def test_odmowa_zlozonego_jpk_typ_2_przyczyna_w_miesiacu_obowiazku_podaje_droge_przez_ksef(cfg, conn, ksef, fv2):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", okres="2026-10", zlozono="2026-11-25", status="przyjete"
    )
    _odmowa_zlozonego_jpk_z_droga(
        cfg, conn, ksef, komunikat="program nie ujmie", typ_korekty=2, data_wystawienia=date(2026, 11, 5),
        termin_platnosci=date(2026, 11, 12), przyczyna_od_wystawienia=False, data_przyczyny=date(2026, 10, 20),
    )

# --- Wiersz poleceń `faktury koryguj` ------------------------------------

_ARGV_KORYGUJ = (
    "faktury", "koryguj",
    "--faktura", "FV/2026/2",
    "--pozycja", "1:900.00",
    "--przyczyna", _PRZYCZYNA,
    "--typ-korekty", "1",
    "--data", "2026-10-19",
    "--termin", "2026-10-23",
)

def _podmiot_cli(tmp_path: Path, forma_prawna: str) -> Path:
    from eliczydlo.uslugi import inicjacja

    return inicjacja.zaloz_podmiot(
        tmp_path / forma_prawna,
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip="1122003017",
        nazwa="Testowa",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna=forma_prawna,
    ).plik_config

@pytest.fixture
def wywolania(monkeypatch) -> list[dict]:
    """Podmienia usługę korekty — test CLI sprawdza parsowanie, bramy i
    przekazanie argumentów, nie KSeF (ten jest wyżej, przez mock HTTP)."""
    zapisane: list[dict] = []

    def falszywa(cfg, conn, **kwargs):
        zapisane.append(kwargs)
        raise FakturyError("odmowa z testu", kod="faktury.korekta_niedozwolona")

    monkeypatch.setattr(uslugi_faktury, "koryguj_i_zaksieguj", falszywa)
    return zapisane

def test_cli_koryguj_drukuje_ostrzezenie_pliku_upo(tmp_path, monkeypatch, capsys):
    """Korekta przyjęta w KSeF, a zapis UPO nie wyszedł: `faktury koryguj` ma wypisać to ostrzeżenie jak
    `faktury wystaw`, a kod wyjścia zostaje 0, bo korekta jest w KSeF i zaksięgowana. Przed poprawką wydruk pomijał
    pole `ostrzezenie_pliku_upo`. Kwoty nie dotyczą tego testu."""
    from types import SimpleNamespace

    from eliczydlo.__main__ import main
    from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania

    def sukces(cfg, conn, **kwargs):
        wystawienie = SimpleNamespace(
            faktura_id=1,
            numer="FK/2026/1",
            status="przyjeta",
            nr_ksef="TEST-KSEF-0001",
            sciezka_upo=None,
            ostrzezenia_bialej_listy=[],
            ostrzezenia_bezpieczenstwa=[],
            ostrzezenia_vat_ue=[],
            ostrzezenia_terminu=[],
            ostrzezenie_pliku_upo="Brak miejsca na dysku.",
        )
        return WynikWystawieniaIZaksiegowania(
            wystawienie=wystawienie,
            dane=None,
            sciezka_pdf=None,
            kpir_wpis_id=None,
            rejestr_vat_id=None,
            eksport=[],
            ostrzezenie_zapisu=None,
        )

    monkeypatch.setattr(uslugi_faktury, "koryguj_i_zaksieguj", sukces)

    plik = _podmiot_cli(tmp_path, "jdg")
    assert main(["--config", str(plik), *_ARGV_KORYGUJ]) == 0
    assert "  OSTRZEŻENIE (plik UPO, wystawienie zostaje): Brak miejsca na dysku." in capsys.readouterr().out


def test_cli_koryguj_przekazuje_argumenty_do_uslugi(tmp_path, wywolania, capsys):
    from eliczydlo.__main__ import main

    plik = _podmiot_cli(tmp_path, "jdg")
    assert main(["--config", str(plik), *_ARGV_KORYGUJ]) == 1
    assert "BŁĄD: odmowa z testu" in capsys.readouterr().out
    [kwargs] = wywolania
    assert kwargs["numer_korygowanej"] == "FV/2026/2"
    assert kwargs["nowe_netto"] == {1: Decimal("900.00")}
    assert kwargs["przyczyna"] == _PRZYCZYNA
    assert kwargs["typ_korekty"] == 1
    assert kwargs["data_wystawienia"] == date(2026, 10, 19)
    assert kwargs["termin_platnosci"] == date(2026, 10, 23)
    assert kwargs["srodowisko"] is None

def test_cli_koryguj_brama_srodowiska_jak_faktury_wystaw(tmp_path, wywolania, capsys):
    from eliczydlo.__main__ import main

    plik = _podmiot_cli(tmp_path, "jdg")
    assert main(["--config", str(plik), *_ARGV_KORYGUJ, "--srodowisko", "prod"]) == 1
    assert "--potwierdzam-srodowisko" in capsys.readouterr().out
    assert wywolania == []

    assert main(["--config", str(plik), *_ARGV_KORYGUJ, "--srodowisko", "prod",
                 "--potwierdzam-srodowisko"]) == 1
    assert [k["srodowisko"] for k in wywolania] == ["prod"]

@pytest.mark.parametrize("pozycja", ["1", "x:900", "1:abc", "1:NaN"])
def test_cli_koryguj_zly_zapis_pozycji(tmp_path, wywolania, capsys, pozycja):
    from eliczydlo.__main__ import main

    plik = _podmiot_cli(tmp_path, "jdg")
    argv = list(_ARGV_KORYGUJ)
    argv[argv.index("1:900.00")] = pozycja
    assert main(["--config", str(plik), *argv]) == 1
    assert "BŁĄD: --pozycja" in capsys.readouterr().out
    assert wywolania == []


def test_cli_koryguj_ta_sama_pozycja_dwa_razy_odmawia_przed_usluga(tmp_path, wywolania, capsys):
    """`--pozycja 1:900.00 --pozycja 1:90.00` to sprzeczność. Bez odmowy CLI wzięłby ostatnią wartość (90,00 zł)
    i poszedłby do KSeF, więc usługa nie może zostać wywołana."""
    from eliczydlo.__main__ import main

    plik = _podmiot_cli(tmp_path, "jdg")
    argv = [*_ARGV_KORYGUJ, "--pozycja", "1:90.00"]
    assert main(["--config", str(plik), *argv]) == 1
    out = capsys.readouterr().out
    assert "BŁĄD: --pozycja" in out
    assert "podana dwa razy" in out
    assert wywolania == []


def test_cli_koryguj_spolce_idzie_do_ksiag_nie_do_kpir(tmp_path, wywolania, capsys):
    """Spółka nie dostaje już odmowy KPiR w dyspozytorze: tor wybiera `_polecenie_faktury_koryguj`
    (`prowadzi_ksiegi_handlowe`). Bez faktury w bazie korekta odmawia przed numerem,
    a funkcja KPiR nie jest wołana."""
    from eliczydlo.__main__ import main

    plik = _podmiot_cli(tmp_path, "sp_zoo")
    assert main(["--config", str(plik), *_ARGV_KORYGUJ]) == 1
    out = capsys.readouterr().out
    assert "Nie ma faktury sprzedaży o numerze FV/2026/2" in out
    assert "a nie podatkową księgę przychodów i rozchodów" not in out
    assert wywolania == []


def _wynik_korekty_po_wysylce(**pola):
    """Wynik usługi korekty po wysyłce do KSeF. CLI nie niesie `http`, więc adapter jest podmieniany;
    sprawdzamy to, co CLI robi z takim wynikiem, a nie samo KSeF."""
    from eliczydlo.faktury.wystaw import WynikWystawienia
    from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania

    wystawienie = WynikWystawienia(
        faktura_id=9,
        numer="FK/2026/1",
        status="wyslana",
        tryb_wystawienia="online",
        nr_ksef="KSEF-KOREKTA-1",
        sciezka_xml=Path("FK-2026-1.xml"),
        sciezka_upo=None,
        ostrzezenia_bialej_listy=[],
        rachunek_iban="PL61109010140000071219812874",
        rachunek_bank=None,
    )
    domyslne = {"dane": None, "sciezka_pdf": None, "kpir_wpis_id": None, "rejestr_vat_id": None}
    return WynikWystawieniaIZaksiegowania(wystawienie=wystawienie, eksport=[], **{**domyslne, **pola})


def test_cli_koryguj_po_awarii_przed_danymi_nie_czyta_kwot_z_none(tmp_path, monkeypatch, capsys):
    """Awaria po wysyłce, zanim zbudowano dane korekty, daje `dane=None`. CLI ma wtedy
    nie drukować różnicy kwot i zakończyć się kodem 1, a nie `AttributeError` po wysłaniu."""
    from eliczydlo.__main__ import main
    from eliczydlo.klienci import polecenia

    wynik = _wynik_korekty_po_wysylce(
        nie_dokonczono="Faktura FK/2026/1 JEST w KSeF, ale program nie dokończył zapisu."
    )
    monkeypatch.setattr(polecenia, "koryguj_fakture", lambda *a, **k: wynik)

    plik = _podmiot_cli(tmp_path, "jdg")
    assert main(["--config", str(plik), *_ARGV_KORYGUJ]) == 1
    out = capsys.readouterr().out
    assert "JEST w KSeF" in out
    assert "różnica" not in out


def test_cli_koryguj_po_odmowie_kpir_drukuje_zakaz_i_konczy_kodem_1(tmp_path, monkeypatch, capsys):
    from eliczydlo.__main__ import main
    from eliczydlo.klienci import polecenia

    zdanie = (
        "Faktura FK/2026/1 (numer KSeF KSEF-KOREKTA-1) (id=9) jest w KSeF, ale wpisu w KPiR nie ma: "
        "zamknięty miesiąc\n"
        "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF.\n"
        "SKUTEK: rejestr VAT jest zasilony, przychód w KPiR nie."
    )
    wynik = _wynik_korekty_po_wysylce(
        sciezka_pdf=Path("FK-2026-1.pdf"), rejestr_vat_id=4, odmowa_kpir=zdanie
    )
    monkeypatch.setattr(polecenia, "koryguj_fakture", lambda *a, **k: wynik)

    plik = _podmiot_cli(tmp_path, "jdg")
    assert main(["--config", str(plik), *_ARGV_KORYGUJ]) == 1
    wydruk = capsys.readouterr().out
    assert "KSEF-KOREKTA-1" in wydruk
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in wydruk
    assert "zasilono rejestr VAT" in wydruk


def test_korekta_bez_odpowiedzi_ksef_nie_idzie_drugi_raz_po_zmianie_roku(cfg, conn, monkeypatch):
    """Ręcznie: FV/2026/2 na 600,00 zł netto. Korekta TypKorekty=2 z 31.12.2026 podnosi ją do 900,00 zł netto,
    czyli +300,00 zł netto i 69,00 zł VAT (23 %). Odpowiedź KSeF ginie (ReadTimeout), więc szkic FK/2026/1
    zostaje 'robocza' z otwartą próbą. Ponowienie z 04.01.2027 nie może zarezerwować FK/2027/1 ani wysłać
    drugiej korekty: odmowa przed numerem i zero żądań do KSeF."""
    inny = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    zadania: list[str] = []
    mock = _KSeF([_KSEF_FV1, _KSEF_FV2, _KSEF_FK1, "1122003017-20261020-0F0F0F000000-3B"])

    def licz_zadania(request: httpx.Request) -> httpx.Response:
        zadania.append(request.url.path)
        return mock(request)

    def utrata_odpowiedzi(*_a, **_k):
        raise httpx.ReadTimeout("brak odpowiedzi KSeF")

    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))
    with httpx.Client(transport=httpx.MockTransport(licz_zadania)) as client:
        _wystaw_fv(cfg, conn, client, nabywca=inny, netto="100.00", dzien=date(2026, 10, 7),
                   termin=date(2026, 10, 14), tp=False)
        _wystaw_fv(cfg, conn, client, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                   termin=date(2026, 10, 17), tp=True)
        monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(utrata_odpowiedzi))
        with pytest.raises(httpx.ReadTimeout):
            _koryguj(cfg, conn, client, typ_korekty=2, nowe_netto={1: Decimal("900.00")},
                     data_wystawienia=date(2026, 12, 31), termin_platnosci=date(2026, 12, 31),
                     przyczyna_od_wystawienia=False,
                     data_przyczyny=date(2026, 12, 31))
        przed = len(zadania)

        with pytest.raises(KsefError) as blad:
            _koryguj(cfg, conn, client, typ_korekty=2, nowe_netto={1: Decimal("900.00")},
                     data_wystawienia=date(2027, 1, 4), termin_platnosci=date(2027, 1, 4))
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"
    assert "FK/2026/1" in str(blad.value)
    assert len(zadania) == przed
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'FK'").fetchone()[0] == 1


def test_korekta_do_innego_srodowiska_niz_przyjecie_odmawia_przed_numerem(cfg, conn, ksef, fv2):
    """C202#6: FV/2026/2 przyjęta w KSeF środowiska test. Korekta z `srodowisko="prod"` poszłaby pod numer KSeF,
    którego produkcja nie zna, a wysłanej korekty nie cofnie się. Ręcznie: korekta 600,00 zł netto do 900,00 zł netto to
    +300,00 zł netto i +69,00 zł VAT (23 %). Odmowa przed numerem: żadna FK nie powstaje i nic nie idzie do KSeF."""
    przed = _liczba_faktur(conn)
    with pytest.raises(FakturyError, match="środowiska 'test'") as blad:
        _koryguj(cfg, conn, ksef, srodowisko="prod")
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


def test_korekta_po_zakonczeniu_dzialalnosci_odmawia_przed_numerem_i_wysylka(cfg, conn, ksef, fv2, monkeypatch):
    """Ręcznie: działalność kończy się 15.12.2026. Korekta TypKorekty=2 z 21.12.2026 (zwrot części towaru)
    obniży FV/2026/2 z 600,00 zł do 450,00 zł netto, czyli -150,00 zł netto i -34,50 zł VAT (23 %). Przychodu po
    zakończeniu nie ma gdzie ujmować w KPiR, więc odmowa ma być PRZED numerem i PRZED wysyłką do KSeF."""
    from eliczydlo.bledy import KpirError

    zakonczona = replace(cfg, dane_surowe={
        **cfg.dane_surowe,
        "dzialalnosc": {**cfg.dane_surowe["dzialalnosc"], "data_zakonczenia": date(2026, 12, 15)},
    })

    def nie_wysylaj(*_a, **_k):
        raise AssertionError("wysyłka do KSeF przed odmową po zakończeniu działalności")

    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(nie_wysylaj))
    przed = _liczba_faktur(conn)
    with pytest.raises(KpirError) as blad:
        _koryguj(zakonczona, conn, ksef, typ_korekty=2, nowe_netto={1: Decimal("450.00")},
                 data_wystawienia=date(2026, 12, 21), termin_platnosci=date(2026, 12, 21))
    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


def _przelacz_na_ryczalt(conn) -> None:
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_ryczaltowiec_wystawia_fakture_zasila_rejestr_vat_bez_wpisu_kpir(cfg, conn, ksef):
    """Ręcznie: podatnik na ryczałcie wystawia FV na 600,00 zł netto, VAT 138,00 zł (23 %). Obowiązek faktury wynika
    z art. 106b ust. 1 pkt 1 ustawy o VAT, niezależnie od formy PIT, więc faktura idzie do KSeF i do rejestru VAT.
    Przychód nie idzie do KPiR (ryczałt jej nie prowadzi); wynik każe wpisać go w ewidencji ryczałtu."""
    _przelacz_na_ryczalt(conn)
    przed = _liczba_faktur(conn)
    # Fixture `conn` zapisuje remanent początkowy jako wiersz kpir_wpis, więc liczy się przyrost, nie zero.
    kpir_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]
    wynik = _wystaw_fv(cfg, conn, ksef, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
                       termin=date(2026, 10, 17), tp=False)

    assert wynik.wystawienie.numer == "FV/2026/1"
    assert _liczba_faktur(conn) == przed + 1
    assert wynik.kpir_wpis_id is None
    assert wynik.rejestr_vat_id is not None
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == kpir_przed
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 1
    assert wynik.ostrzezenie_zapisu is not None
    assert "ryczalt przychod dodaj" in wynik.ostrzezenie_zapisu


def test_ryczaltowiec_koryguje_fakture_bez_wpisu_kpir(cfg, conn, ksef, fv2):
    """Ręcznie: korekta FV/2026/2 z 600,00 zł na 900,00 zł netto to +300,00 zł netto i +69,00 zł VAT (23 %).
    Podatnik na ryczałcie: korekta idzie do KSeF i do rejestru VAT, a do KPiR nie dopisuje się nic."""
    _przelacz_na_ryczalt(conn)
    kpir_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]

    wynik = _koryguj(cfg, conn, ksef)

    assert wynik.wystawienie.numer.startswith("FK/")
    assert wynik.kpir_wpis_id is None
    assert wynik.rejestr_vat_id is not None
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == kpir_przed


def test_ryczaltowiec_faktura_nie_jest_na_liscie_niezaksiegowanych(cfg, conn, ksef):
    """Faktura ryczałtu ma wpis VAT i nie ma wpisu KPiR, z którego programu nie zamierza korzystać. Nie wolno jej
    pokazywać jako niedokończonego księgowania, bo `dokoncz-ksiegowanie` wpisałby ją do KPiR."""
    _przelacz_na_ryczalt(conn)
    _wystaw_fv(cfg, conn, ksef, nabywca=_POWIAZANY, netto="600.00", dzien=date(2026, 10, 10),
               termin=date(2026, 10, 17), tp=False)

    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []


def _zmien_forme_na_ryczalt_od(conn, od: date) -> None:
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_korekta_typ2_po_zmianie_na_ryczalt_nie_wraca_na_liste_niezaksiegowanych(cfg, conn, ksef, fv2):
    """Ręcznie: FV/2026/2 na 600,00 zł netto z 10.10.2026 jest w KPiR na skali (bez profilu ryczałtu). Od 1.11.2026
    podatnik jest na ryczałcie. Korekta TypKorekty=2 z 5.11.2026 księguje się w dniu wystawienia, czyli na ryczałcie:
    nie idzie do KPiR i lista niezaksięgowanych jej nie pokazuje. Wcześniej lista liczyła ją z daty sprzedaży
    korygowanej (10.10, skala), więc brakowało jej wpisu KPiR, którego `dokoncz-ksiegowanie` nie można było zapisać."""
    kpir_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]
    _zmien_forme_na_ryczalt_od(conn, date(2026, 11, 1))

    # Podwyżka z innego miesiąca wymaga przyczyny (art. 29a ust. 17 ustawy o VAT, `_sprawdz_podwyzke_z_innego_miesiaca`).
    # Przyczyna powstała 5.11, czyli w miesiącu korekty, więc korekta idzie w listopadzie, jak opisuje docstring.
    wynik = _koryguj(
        cfg, conn, ksef, typ_korekty=2, data_wystawienia=date(2026, 11, 5), termin_platnosci=date(2026, 11, 12),
        przyczyna_od_wystawienia=False, data_przyczyny=date(2026, 11, 5),
    )

    assert wynik.wystawienie.numer.startswith("FK/")
    assert wynik.kpir_wpis_id is None
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == kpir_przed
    assert uslugi_faktury.niezaksiegowane(cfg, conn) == []


def test_korekta_typ1_po_zmianie_na_ryczalt_nie_omija_odmowy_miesiaca_kpir(cfg, conn, ksef, fv2):
    """Ręcznie: FV/2026/2 z 10.10.2026 jest w KPiR w październiku (skala). Od 1.11.2026 podatnik jest na ryczałcie.
    Korekta TypKorekty=1 z 5.11.2026 ma skutek w dacie ujęcia faktury pierwotnej, więc jej wpis KPiR jest w październiku.
    Forma liczona z 5.11 kierowała ją na ryczałt i korekta wychodziła do KSeF bez odmowy. Teraz forma idzie za
    dniem korygowanej, wpis jest poza miesiącem korekty, więc program odmawia przed numerem."""
    przed = _liczba_faktur(conn)
    _zmien_forme_na_ryczalt_od(conn, date(2026, 11, 1))

    with pytest.raises(FakturyError) as blad:
        _koryguj(
            cfg, conn, ksef, typ_korekty=1, data_wystawienia=date(2026, 11, 5), termin_platnosci=date(2026, 11, 12),
            przyczyna_od_wystawienia=True,
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "KPiR" in str(blad.value)
    assert _liczba_faktur(conn) == przed


def test_korekta_faktury_brakid_z_flaga_budowlana_nie_jest_odmawiana(cfg, conn, ksef, monkeypatch):
    """Faktura BrakID z flagą usługi budowlanej zapisana przed kontrolą odmowy: ta kontrola odmawia tylko zwykłej
    fakturze, nie jej korekcie, bo korekta dziedziczy flagę z korygowanej (art. 106j ust. 1 ustawy o VAT).
    Ręcznie: FV/2026/1 na 600,00 zł netto, VAT 23 % = 138,00 zł, brutto 738,00 zł. Korekta do 900,00 zł netto
    to +300,00 zł netto, +69,00 zł VAT, +369,00 zł brutto."""
    konsument = Podmiot(
        nip="", nazwa="Jan Nowak", adres_l1="ul. Lipowa 3", adres_l2="00-002 Warszawa", rodzaj_id="brak_id",
    )
    # Faktura zapisana przed kontrolą odmowy: wystawiona z jej ominięciem.
    monkeypatch.setattr(faktury_wystaw, "_sprawdz_budowlana_nabywca", lambda _dane: None)
    pierwotna = uslugi_faktury.wystaw_i_zaksieguj(
        cfg,
        conn,
        lambda numer: replace(
            _fv(numer, nabywca=konsument, netto="600.00", dzien=date(2026, 10, 10), termin=date(2026, 10, 17)),
            usluga_budowlana=True,
        ),
        kontekst=kontekst_testowy("korekta"),
        rok=2026,
        nabywca_nip="",
        srodowisko="test",
        tp=False,
        http=ksef,
    )
    monkeypatch.undo()
    assert pierwotna.wystawienie.status == "przyjeta"

    wynik = _koryguj(cfg, conn, ksef, numer_korygowanej="FV/2026/1", nowe_netto={1: Decimal("900.00")})

    assert (wynik.wystawienie.numer, wynik.wystawienie.status) == ("FK/2026/1", "przyjeta")
    assert (wynik.dane.netto, wynik.dane.vat, wynik.dane.brutto) == (
        Decimal("300.00"), Decimal("69.00"), Decimal("369.00")
    )
    flaga = conn.execute(
        "SELECT usluga_budowlana FROM faktura_sprzedazy WHERE id = ?", (wynik.wystawienie.faktura_id,)
    ).fetchone()[0]
    assert flaga == 1
    assert b"<BrakID>1</BrakID>" in wynik.wystawienie.sciezka_xml.read_bytes()


def test_cena_korekty_zaokraglona_do_8_miejsc_przechodzi_gdy_netto_zgadza_sie_do_grosza():
    # Ręcznie: 3 szt. po 100,00 zł netto (300,00). Korekta do 200,00 zł netto: cena 200 / 3 = 66,66666667
    # (8 miejsc, zaokrąglenie połówkowe w górę), 3 × 66,66666667 = 200,00000001, po zaokrągleniu do grosza 200,00.
    korygowana = DaneFaktury(
        jst=False,
        gv=False,
        numer="FV/2026/3",
        data_wystawienia=date(2026, 10, 10),
        data_sprzedazy=date(2026, 10, 10),
        miejsce_wystawienia="Wejherowo",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_POWIAZANY,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Dostawa towaru", ilosc=Decimal("3"), jm="szt.", cena_netto=Decimal("100.00"),
                stawka_vat="23",
            ),
        ),
        termin_platnosci=date(2026, 10, 17),
    )
    zbuduj = faktury_korekta.przygotuj_korekte(
        korygowana,
        nr_ksef_korygowanej=_KSEF_FV2,
        nowe_netto={1: Decimal("200.00")},
        przyczyna=_PRZYCZYNA,
        typ_korekty=2,
        data_wystawienia=date(2026, 10, 19),
        termin_platnosci=None,
        okres_obowiazku="2026-10",
    )
    nowa = zbuduj("FK/2026/1").pozycje[1]
    assert nowa.cena_netto == Decimal("66.66666667")
    assert nowa.wartosc_netto == Decimal("200.00")


@pytest.mark.parametrize("data_korekty, dzisiaj", [(date(2026, 11, 30), date(2026, 12, 2)), (date(2026, 12, 3), date(2026, 12, 2))])
def test_korekta_online_z_data_innej_niz_dzis_odmawia_przed_numerem_i_wysylka(cfg, conn, ksef, fv2, monkeypatch, data_korekty, dzisiaj):
    """Ręcznie: FV/2026/2 na 600,00 zł netto (VAT 138,00 zł). Korekta TypKorekty=2 podnosi ją do 900,00 zł netto,
    czyli +300,00 zł netto i +69,00 zł VAT (23 %). Wysyłka dziń (2.12.2026) z datą 30.11 albo 3.12 wpisałaby VAT
    do innego miesiąca niż ten, w którym faktura idzie do KSeF. Odmowa przed numerem i przed wysyłką."""

    def nie_wysylaj(*_a, **_k):
        raise AssertionError("wysyłka korekty z datą innej niż dzisiejsza")

    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(nie_wysylaj))
    przed = _liczba_faktur(conn)
    with pytest.raises(FakturyError, match="dzisiejsza") as blad:
        _koryguj(cfg, conn, ksef, typ_korekty=2, data_wystawienia=data_korekty, termin_platnosci=None,
                 dzisiaj=dzisiaj)
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert _liczba_faktur(conn) == przed
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


# --- Korekta FV z usługą z art. 19a ust. 5 pkt 4 bez terminu (KPiR) ------

class _DzienKorekty(date):
    """Dzień wysyłki korekty: adapter bierze go z zegara, a korekta online ma datę wystawienia równą dzisiejszej."""

    @classmethod
    def today(cls) -> date:
        return date(2026, 10, 19)

    @classmethod
    def fromisoformat(cls, napis: str) -> date:
        return date.fromisoformat(napis)


def test_korekta_fv_art19a_bez_terminu_odmawia_przed_numerem(cfg, conn, fv_art19a, monkeypatch):
    """Korekta FV/2026/1 (usługa z art. 19a ust. 5 pkt 4) bez terminu na KPiR: odmowa `FakturyError` przed numerem,
    a nie `ValueError` z treści faktury. Okno i strona wołają tę samą funkcję co CLI (`koryguj_fakture_z_formularza`)."""
    from eliczydlo.klienci import polecenia

    monkeypatch.setattr(polecenia, "date", _DzienKorekty)
    przed = _liczba_faktur(conn)
    with pytest.raises(FakturyError, match="Termin płatności") as blad:
        polecenia.koryguj_fakture_z_formularza(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta art. 19a bez terminu"),
            numer_korygowanej="FV/2026/1",
            pozycje=["1:900,00"],
            przyczyna=_PRZYCZYNA,
            typ_korekty=1,
            data_wystawienia="2026-10-19",
            termin="",
            srodowisko="test",
            http=fv_art19a,
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "--termin" in str(blad.value)
    assert _liczba_faktur(conn) == przed
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy WHERE koryguje_fakture_id IS NOT NULL").fetchone()[0] == 0
    assert numeracja.niedokonczony_szkic(conn, 2026, "FK") is None


def test_korekta_fv_art19a_z_terminem_przechodzi(cfg, conn, fv_art19a, monkeypatch):
    """Ta sama korekta z terminem 2026-10-23 idzie do KSeF. Ręcznie: 900,00 − 600,00 = 300,00 zł netto,
    VAT 23 %: 207,00 − 138,00 = 69,00 zł, brutto 1107,00 − 738,00 = 369,00 zł."""
    from eliczydlo.klienci import polecenia

    monkeypatch.setattr(polecenia, "date", _DzienKorekty)
    wynik = polecenia.koryguj_fakture_z_formularza(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta art. 19a z terminem"),
        numer_korygowanej="FV/2026/1",
        pozycje=["1:900,00"],
        przyczyna=_PRZYCZYNA,
        typ_korekty=1,
        data_wystawienia="2026-10-19",
        termin="2026-10-23",
        srodowisko="test",
        http=fv_art19a,
    )
    assert (wynik.wystawienie.numer, wynik.wystawienie.status, wynik.wystawienie.nr_ksef) == (
        "FK/2026/1", "przyjeta", _KSEF_FK1
    )
    assert (wynik.dane.netto, wynik.dane.vat, wynik.dane.brutto) == (
        Decimal("300.00"), Decimal("69.00"), Decimal("369.00")
    )


def test_cli_koryguj_fv_art19a_bez_terminu_odmawia_a_z_terminem_przechodzi(jdg, monkeypatch, capsys):
    """`faktury koryguj` na KPiR (JDG) dla FV/2026/1 z usługą z art. 19a ust. 5 pkt 4: bez `--termin` CLI odmawia
    komunikatem o terminie (kod 1, bez śladu stosu) i nie rezerwuje numeru FK. Z `--termin 2026-10-23` korekta przechodzi."""
    from eliczydlo.__main__ import main
    from eliczydlo.core import config as core_config
    from eliczydlo.klienci import polecenia

    monkeypatch.setattr(polecenia, "date", _DzienKorekty)
    # Wystawienie FV sprawdza układ certyfikatu, a program nie wybiera źródła sekretów sam: fixture JDG go nie zapisuje.
    with jdg.open("a", encoding="utf-8") as plik:
        plik.write(f'\n[sekrety]\nzrodlo = "dpapi"\nkatalog = "{(jdg.parent / "sekrety-nieistniejace").as_posix()}"\n')
        # Fixture `jdg` ma tylko przełącznik środowiska; wysyłka FV bierze adres bramki z tej sekcji.
        plik.write('\n[ksef.srodowiska.test]\nbase_url = "https://mock-ksef.test/api/v2"\n')
    cfg = core_config.wczytaj(sciezka_config=jdg)
    transport = httpx.MockTransport(_KSeF([_KSEF_FV1, _KSEF_FK1]))
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        with httpx.Client(transport=transport) as client:
            _wystaw_fv_art19a(cfg, conn, client)
    finally:
        conn.close()

    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)
    argv = [
        "--config", str(jdg), "faktury", "koryguj", "--faktura", "FV/2026/1", "--pozycja", "1:900.00",
        "--przyczyna", _PRZYCZYNA, "--typ-korekty", "1", "--data", "2026-10-19",
    ]
    assert main(argv) == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "--termin" in wyjscie

    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        assert conn.execute(
            "SELECT count(*) FROM faktura_sprzedazy WHERE koryguje_fakture_id IS NOT NULL"
        ).fetchone()[0] == 0
    finally:
        conn.close()

    assert main([*argv, "--termin", "2026-10-23"]) == 0
    assert "Wystawiono fakturę korygującą FK/2026/1 do FV/2026/1" in capsys.readouterr().out


def test_korekta_dla_pracodawcy_bez_zgody_9a_odmawia_przed_numerem_a_ze_zgoda_ksieguje_roznice(cfg, conn, ksef):
    """Art. 9a: FV/2026/1 na 10000,00 zł netto wystawiona, zanim NIP nabywcy trafi do `nip_pracodawcow`. Korekta na
    9000,00 zł (różnica -1000,00 zł netto) bez potwierdzenia odmawia przed numerem i wysyłką. Ze zgodą idzie do KSeF,
    a wpis KPiR niesie różnicę -1000,00 zł. Przed poprawką korekta odmawia zawsze, bo parametru zgody nie ma."""
    nabywca = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")
    fv = _wystaw_fv(cfg, conn, ksef, nabywca=nabywca, netto="10000.00", dzien=date(2026, 10, 10),
                    termin=date(2026, 10, 17), tp=False).wystawienie
    assert fv.numer == "FV/2026/1"
    cfg_pracodawca = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={**cfg.dane_surowe, "podatki": {"nip_pracodawcow": ["1111111111"]}},
    )
    faktur_przed = _liczba_faktur(conn)

    # Obniżka podstawy idzie TypKorekty=2 (skutek w okresie przesłania, art. 29a ust. 13): z TypKorekty=1 program odmawia
    # wcześniej, w `przygotuj_korekte`, zanim dojdzie do zgody art. 9a.
    with pytest.raises(stop_9a.PodatkiError):
        _koryguj(cfg_pracodawca, conn, ksef, numer_korygowanej="FV/2026/1", nowe_netto={1: Decimal("9000.00")},
                 data_wystawienia=date(2026, 10, 19), typ_korekty=2)
    assert _liczba_faktur(conn) == faktur_przed
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'FK'").fetchone()[0] == 0

    kor = _koryguj(cfg_pracodawca, conn, ksef, numer_korygowanej="FV/2026/1", nowe_netto={1: Decimal("9000.00")},
                   data_wystawienia=date(2026, 10, 19), typ_korekty=2, potwierdzono_9a=True)
    assert kor.wystawienie.numer == "FK/2026/1"
    assert conn.execute(
        "SELECT potwierdzono_9a FROM faktura_sprzedazy WHERE id = ?", (kor.wystawienie.faktura_id,)
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (kor.kpir_wpis_id,)
    ).fetchone()[0] == "-1000.00"
