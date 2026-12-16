"""WNT, import towarów art. 33a i dowody wywozu (WDT, eksport) w JPK_V7M i VAT-UE.

Każda kwota jest policzona ręcznie w komentarzu: kurs i stawka z testu, rachunek
z przepisu. Testy sprawdzają obserwowalny skutek: wiersz JPK, element XML po
walidacji XSD, odmowę z kodem.

Dane testowe są zmyślone: numery VAT UE bez sumy kontrolnej (schema ich nie
sprawdza), NIP testowy z conftest.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.vat_ue import dane as vat_dane
from eliczydlo.vat_ue import xml as vat_xml
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd"
_OKRES = "2026-09"
_WYTWORZONO = datetime(2026, 10, 20, 8, 0, 0)


@pytest.fixture
def cfg_i_baza(tmp_path):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _wnt(conn, *, dowod: str = "DE-FV/2026/9", nr_vat: str = "DE123456789", kwota: str = "1000"):
    """WNT 1000 EUR z 10.09.2026, kurs 4,30 (fikstura NBP, bez sieci)."""
    return nabycie.zapisz_wnt(
        conn,
        dowod=dowod,
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy=nr_vat,
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="EUR",
        kwota=Decimal(kwota),
        stawka_vat="23",
        kurs=Decimal("4.30"),
        tabela_nbp="173/A/NBP/2026",
    )


def _faktura(
    conn,
    nr: int,
    *,
    data: str,
    nabywca_nip: str = "123456789",
    kod: str = "DE",
    pozycje: tuple[tuple[str, str], ...] = (("0 WDT", "1000.00"),),
) -> int:
    """Faktura sprzedaży z pozycjami zasilona rejestrem tak jak w produkcji.

    Numer KSeF ma postać ze schemy JPK (NIP-RRRRMMDD-HEX-HEX-HEX), bo JPK
    przechodzi walidację XSD; zmyślony NIP sprzedawcy, bez sumy kontrolnej."""
    numer = f"FV/2026/{nr}"
    nr_ksef = f"1122003017-{data.replace('-', '')}-ABCDEF-123456-{nr:02X}"
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik
        ) VALUES (?, 2026, ?, ?, ?, '1122003017', ?, 'Kontrahent', 'ul. Testowa 1',
                  'vat', '0', '0', '0', 'przyjeta', ?, ?, 'vat_ue', 0)
        """,
        (numer, nr, data, data, nabywca_nip, nr_ksef, kod),
    )
    faktura_id = cur.lastrowid
    for lp, (stawka, netto) in enumerate(pozycje, start=1):
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, ?, 'Dostawa', '1', 'szt', ?, ?, ?, '0', ?)
            """,
            (faktura_id, lp, netto, netto, stawka, netto),
        )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    return faktura_id


def _pola_xml(xml: bytes) -> dict[str, str]:
    """Pola P_xx deklaracji z pliku JPK (bez przestrzeni nazw)."""
    root = etree.fromstring(xml)
    return {
        e.tag.split("}")[-1]: e.text or ""
        for e in root.iter()
        if e.tag.split("}")[-1].startswith("P_")
    }


def test_wnt_1000_eur_po_430_daje_k23_k24_i_naliczony(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    wynik = _wnt(conn)
    # 1000 EUR x 4,30 = 4300,00 zł (K_23, K_42); 23 % z 4300 = 989,00 zł (K_24, K_43).
    assert wynik.netto_pln == Decimal("4300.00")
    assert wynik.podatek_pln == Decimal("989.00")
    assert wynik.okres == _OKRES

    dane = jpk_dane.zbierz(conn, _OKRES)
    assert dane.k_23 == Decimal("4300.00")
    assert dane.k_24 == Decimal("989.00")
    assert dane.k_42 == Decimal("4300.00")
    assert dane.k_43 == Decimal("989.00")
    # Należny z WNT równa się naliczonemu: saldo zero, bo towar idzie do działalności opodatkowanej.
    assert dane.podatek_nalezny == dane.podatek_naliczony == Decimal("989.00")
    wiersz = dane.sprzedaz[0]
    assert (wiersz.kod_kraju_tin, wiersz.nr_kontrahenta, wiersz.bfk) == ("DE", "123456789", True)
    assert dane.zakup[0].nr_dostawcy == "123456789"
    assert dane.zakup[0].imp is False


def test_wnt_w_deklaracji_v7m_przechodzi_xsd(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wnt(conn)
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO)
    assert WalidatorXSD(_XSD / "JPK_V7M(3)_schemat.xsd").waliduj(wynik.xml_bytes).ok is True
    pola = _pola_xml(wynik.xml_bytes)
    assert pola["P_23"] == "4300"
    assert pola["P_24"] == "989"
    assert pola["P_37"] == "4300"
    assert pola["P_38"] == "989"
    assert pola["P_42"] == "4300"
    assert pola["P_43"] == "989"
    assert pola["P_51"] == "0"


def test_wnt_w_vat_ue_grupa2_z_numerem_dostawcy(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wnt(conn)
    wynik = uslugi_vat_ue.generuj(
        cfg, conn, _OKRES, "VAT-UE", kontekst=kontekst_testowy(), data_wytworzenia=_WYTWORZONO
    )
    xml = wynik.sciezka_xml.read_bytes()
    assert WalidatorXSD(_XSD / vat_xml.PLIK_XSD_VAT_UE).waliduj(xml).ok is True
    root = etree.fromstring(xml)
    grupy = root.findall(f".//{{{vat_xml.TNS_VAT_UE}}}Grupa2")
    assert len(grupy) == 1
    tekst = {e.tag.split("}")[-1]: e.text for e in grupy[0]}
    # P_Nc: łączna wartość transakcji w zł (podstawa po kursie); P_Nd 1 = nie trójstronna.
    assert tekst == {"P_Na": "DE", "P_Nb": "123456789", "P_Nc": "4300", "P_Nd": "1"}


def test_wnt_bez_grupy_wdt_w_pozycjach_vat_ue(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    stan = vat_dane.zbierz(conn, _OKRES)
    assert stan.pozycje == {("WNT", "DE", "123456789", 1): 4300}


def test_import_33a_k25_k26_i_imp_w_zakupie_przechodzi_xsd(cfg_i_baza):
    cfg, conn = cfg_i_baza
    wynik = nabycie.zapisz_import(
        conn,
        dowod="23PL123456789012ABC",
        nazwa_dostawcy="Shenzhen Parts Ltd",
        data_dopuszczenia=date(2026, 9, 5),
        waluta="USD",
        kwota=Decimal("2000"),
        stawka_vat="23",
        kurs=Decimal("3.70"),
        tabela_nbp="170/A/NBP/2026",
    )
    # 2000 USD x 3,70 = 7400,00 zł; 23 % z 7400 = 1702,00 zł (K_26 = K_43).
    assert (wynik.netto_pln, wynik.podatek_pln) == (Decimal("7400.00"), Decimal("1702.00"))

    dane = jpk_dane.zbierz(conn, _OKRES)
    assert dane.k_25 == Decimal("7400.00")
    assert dane.k_26 == Decimal("1702.00")
    # Import ma tę samą parę zakupową co import usług: podstawa w K_42, VAT w K_43 z IMP.
    assert dane.k_42 == Decimal("7400.00")
    assert dane.k_43 == Decimal("1702.00")
    assert dane.zakup[0].imp is True
    assert dane.zakup[0].nr_dostawcy == nabycie.NR_KONTRAHENTA_IMPORTU
    assert dane.sprzedaz[0].nr_kontrahenta == nabycie.NR_KONTRAHENTA_IMPORTU

    xml = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO).xml_bytes
    assert WalidatorXSD(_XSD / "JPK_V7M(3)_schemat.xsd").waliduj(xml).ok is True
    pola = _pola_xml(xml)
    assert pola["P_25"] == "7400"
    assert pola["P_26"] == "1702"


def _wdt_wrzesien(conn) -> int:
    return _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))


# Termin za wrzesień 2026: 25.10.2026 wypada w niedzielę, więc 26.10.2026 (art. 12 § 5 OP).
# Termin za listopad 2026: 25.12.2026 to święto, sobota i niedziela, więc 28.12.2026.


def test_wdt_dowod_w_terminie_wykazany_w_okresie_powstania(cfg_i_baza):
    cfg, conn = cfg_i_baza
    assert nabycie.termin_deklaracji("2026-09") == date(2026, 10, 26)
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 26), dokument="CMR 17/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2026-11").k_21 == Decimal("0")
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO)
    assert _pola_xml(wynik.xml_bytes)["P_21"] == "1000"


def test_wdt_dowod_w_nastepnym_okresie_wykazany_0_proc_dwa_okresy_pozniej(cfg_i_baza):
    # Dowód 20.11.2026 jest po terminie za wrzesień, ale przed terminem za listopad: przy okresie
    # miesięcznym WDT idzie do kolejnego po następnym okresu (art. 42 ust. 12 pkt 2), ze stawką 0 %.
    cfg, conn = cfg_i_baza
    assert nabycie.termin_deklaracji("2026-11") == date(2026, 12, 28)
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 11, 20), dokument="CMR 17/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2026-10").k_21 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2026-11").k_21 == Decimal("1000.00")
    wynik = v7m.generuj(conn, cfg, "2026-11", data_wytworzenia=_WYTWORZONO)
    assert _pola_xml(wynik.xml_bytes)["P_21"] == "1000"


def test_wdt_bez_dowodu_wykazany_ze_stawka_krajowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23")
    dane = jpk_dane.zbierz(conn, "2026-11")
    # Dostawa 1000 zł po stawce krajowej 23 %: 1000 x 23 % = 230,00 zł (art. 41 ust. 1 ustawy o VAT).
    assert dane.k_19 == Decimal("1000.00")
    assert dane.k_20 == Decimal("230.00")
    assert dane.k_21 == Decimal("0")
    assert dane.odmowy_pozycji == ()
    assert jpk_dane.zbierz(conn, "2026-09").k_19 == Decimal("0")
    pola = _pola_xml(v7m.generuj(conn, cfg, "2026-11", data_wytworzenia=_WYTWORZONO).xml_bytes)
    assert pola["P_19"] == "1000"
    assert pola["P_20"] == "230"


def test_wdt_bez_stawki_krajowej_odmawia_tylko_pozycji(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wdt_wrzesien(conn)
    _faktura(conn, 2, data="2026-11-05", nabywca_nip="123456789", kod="PL", pozycje=(("23", "500.00"),))
    dane = jpk_dane.zbierz(conn, "2026-11")
    # Pozostała sprzedaż za listopad wchodzi do JPK; odmowa dotyczy tylko WDT bez stawki.
    assert dane.k_19 == Decimal("500.00")
    assert len(dane.odmowy_pozycji) == 1
    assert "rejestr-vat stawka-krajowa" in dane.odmowy_pozycji[0]
    pola = _pola_xml(v7m.generuj(conn, cfg, "2026-11", data_wytworzenia=_WYTWORZONO).xml_bytes)
    assert pola["P_19"] == "500"


def test_wdt_dowod_po_terminie_daje_korekte_za_okres_powstania(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 1, 12), dokument="CMR 17/2026"
    )
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2027, 1, 12)) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    # Art. 42 ust. 12a: WDT wraca do okresu powstania obowiązku, a nie do okresu otrzymania.
    assert "za 2026-09" in korekty[0].komunikat
    # Program nie zmienia złożonego JPK sam: korekta jest pozycją dla człowieka.
    assert jpk_dane.zbierz(conn, "2026-11").k_19 == Decimal("1000.00")


def test_eksport_dowod_po_terminie_korekta_w_okresie_otrzymania(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23")
    # Eksport idzie do okresu następnego (art. 41 ust. 7), tj. za październik. Bez dowodu do terminu za październik
    # (25.11.2026) idzie ze stawką krajową: 2000 zł x 23 % = 460,00 zł. Dowód 1.12.2026 przyszedł po terminie,
    # więc JPK nie zmienia się sam, a korekta na 0 % wraca do okresu otrzymania (art. 41 ust. 9).
    assert jpk_dane.zbierz(conn, "2026-10").k_20 == Decimal("460.00")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 12, 1), dokument="MRN 26PL1"
    )
    assert jpk_dane.zbierz(conn, "2026-10").k_20 == Decimal("460.00")
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 12, 1)) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    assert "za 2026-12" in korekty[0].komunikat


def test_brak_dowodu_ma_pozycje_z_terminem_deklaracji(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _wdt_wrzesien(conn)
    przed = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "brak_dowodu"]
    assert [p.termin for p in przed] == [date(2026, 10, 26)]
    po = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 11, 1)) if p.rodzaj_pozycji == "brak_dowodu"]
    assert [p.termin for p in po] == [date(2026, 12, 28)]


def test_wdt_dowod_po_terminie_wchodzi_do_korekty_zlozonego_okresu(cfg_i_baza, monkeypatch):
    # Dowód 12.01.2027 jest po terminie za wrzesień i za listopad, więc JPK za listopad ma stawkę
    # krajową. Korekta 0 % wraca do okresu powstania obowiązku (art. 42 ust. 12a): dopiero gdy JPK
    # za wrzesień jest już złożony, bo wtedy to korekta, a nie pierwszy JPK.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 1, 12), dokument="CMR 17/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("0")

    monkeypatch.setattr(jpk_dane, "_zlozona_za_okres", lambda conn, okres, kwartalny: okres == "2026-09")
    korekta = jpk_dane.zbierz(conn, "2026-09")
    # 1000 zł podstawy WDT w korekcie za wrzesień, stawka 0 %.
    assert korekta.k_21 == Decimal("1000.00")
    assert korekta.k_19 == Decimal("0")
    # Za listopad zostaje stawka krajowa, którą program wykazał wcześniej.
    assert jpk_dane.zbierz(conn, "2026-11").k_19 == Decimal("1000.00")

    pozycje = [p for p in nabycie.brakujace_wywozu(conn, date(2027, 1, 12)) if p.rodzaj_pozycji == "korekta"]
    assert len(pozycje) == 1
    # Skrzynka wskazuje okres do korekty i polecenie, które ją wykonuje.
    assert pozycje[0].naprawa == "jpk v7m --okres 2026-09 --uzasadnienie TEKST"
    assert "za 2026-09" in pozycje[0].komunikat


def test_wdt_dowod_po_terminie_bez_zlozonego_okresu_nie_wchodzi_do_korekty(cfg_i_baza):
    # Bez złożenia JPK za wrzesień program nie wykazuje korekty: okres zostaje bez WDT.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 1, 12), dokument="CMR 17/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("0")
    wiersze, odmowy = nabycie.wywoz_do_okresu(conn, "2026-09", kwartalny=False, zlozona=False)
    assert wiersze == ()
    assert odmowy == ()


def test_eksport_dowod_po_terminie_korekta_reczna_bez_polecenia(cfg_i_baza):
    # Eksport: korekta podatku należnego w okresie otrzymania dowodu (art. 41 ust. 9) nie ma
    # polecenia, bo program nie wykazuje ujemnej korekty: skrzynka mówi to wprost.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 12, 1), dokument="MRN 26PL1"
    )
    pozycje = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 12, 1)) if p.rodzaj_pozycji == "korekta"]
    assert len(pozycje) == 1
    assert "wykonaj ręcznie" in pozycje[0].naprawa
    assert "art. 41 ust. 9" in pozycje[0].komunikat


def test_vat_ue_wdt_wykazany_w_okresie_dowodu_nie_w_okresie_powstania(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 11, 20), dokument="CMR 17/2026"
    )
    # Informacja VAT-UE idzie za ewidencją: WDT z dowodem w terminie za listopad jest w VAT-UE za listopad.
    assert vat_dane.zbierz(conn, "2026-09").pozycje == {}
    assert vat_dane.zbierz(conn, "2026-11").pozycje == {("WDT", "DE", "123456789", 1): 1000}


def test_stawka_krajowa_spoza_23_8_5_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="0")
    assert blad.value.kod == "rejestr_vat.stawka_krajowa"
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_wywozu").fetchone()[0] == 0


# Terminy z przepisów: 26.10.2026 (za wrzesień), 25.11.2026 (za październik), 28.12.2026 (za listopad, bo 25.12
# to święto, a 26.12 i 27.12 to sobota i niedziela), 27.04.2026 (za marzec, bo 25.04 to sobota, 26.04 niedziela).
@pytest.mark.parametrize(
    ("rodzaj", "okres", "kwartalny", "dowod", "oczekiwane"),
    [
        ("WDT", "2026-09", False, date(2026, 10, 20), ("2026-09", True)),
        ("WDT", "2026-09", False, date(2026, 11, 20), ("2026-11", True)),
        ("WDT", "2026-09", False, None, ("2026-11", False)),
        ("WDT", "2026-09", False, date(2027, 1, 12), ("2026-11", False)),
        ("EKS", "2026-09", False, date(2026, 11, 20), ("2026-10", True)),
        ("EKS", "2026-09", False, None, ("2026-10", False)),
        ("WDT", "2026-01", True, date(2026, 4, 10), ("2026-03", True)),
        ("WDT", "2026-01", True, None, ("2026-06", False)),
        ("WDT", "2026-01", True, date(2026, 7, 10), ("2026-06", True)),
    ],
)
def test_wykazanie_wedlug_art_42_ust_12_i_41_ust_7(rodzaj, okres, kwartalny, dowod, oczekiwane):
    wynik = nabycie.wykazanie(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
    assert (wynik.okres, wynik.zerowa) == oczekiwane


def test_okres_korekty_wedlug_art_42_ust_12a_i_41_ust_9():
    # WDT wraca do okresu powstania obowiązku, eksport do okresu otrzymania dowodu.
    assert nabycie.okres_korekty("WDT", "2026-09", kwartalny=False, dowod=date(2027, 1, 12)) == "2026-09"
    assert nabycie.okres_korekty("EKS", "2026-09", kwartalny=False, dowod=date(2026, 12, 1)) == "2026-12"
    assert nabycie.okres_korekty("EKS", "2026-01", kwartalny=True, dowod=date(2026, 8, 5)) == "2026-09"


def test_dowod_wymaga_stawki_0_proc_odpowiedniego_rodzaju(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura_23 = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("23", "1000.00"),))
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_dowod(
            conn, faktura_sprzedazy_id=faktura_23, rodzaj="WDT", data_otrzymania=date(2026, 9, 20), dokument="CMR 1"
        )
    assert blad.value.kod == "rejestr_vat.dowod_stawka"


@pytest.mark.parametrize(
    ("wywolanie", "kod"),
    [
        (lambda c: _wnt_kwargs(c, kraj="US", nr_vat="US123456789"), "rejestr_vat.nabycie_wnt_kraj"),
        (lambda c: _wnt_kwargs(c, nr_vat="123456789"), "rejestr_vat.zakup_poza_ksef"),
        (lambda c: _wnt_kwargs(c, kurs=None), "rejestr_vat.nabycie_kurs"),
        (lambda c: _wnt_kwargs(c, stawka="0"), "rejestr_vat.nabycie_stawka"),
    ],
)
def test_wnt_odmawia_bez_pewnych_danych(cfg_i_baza, wywolanie, kod):
    _cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        wywolanie(conn)
    assert blad.value.kod == kod
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def _wnt_kwargs(conn, *, kraj: str = "DE", nr_vat: str = "DE123456789", kurs=Decimal("4.30"), stawka: str = "23"):
    return nabycie.zapisz_wnt(
        conn,
        dowod="DE-FV/2026/9",
        nazwa_dostawcy="Muster",
        kraj_dostawcy=kraj,
        nr_vat_dostawcy=nr_vat,
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="EUR",
        kwota=Decimal("1000"),
        stawka_vat=stawka,
        kurs=kurs,
        tabela_nbp="173/A/NBP/2026" if kurs is not None else None,
    )


def test_wnt_zapisany_drugi_raz_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn)
    assert blad.value.kod == "rejestr_vat.nabycie_duplikat"


def test_cli_jpk_v7m_pokazuje_pozycje_poza_jpk(tmp_path, capsys, monkeypatch):
    """Pozycja wykluczona z JPK (WDT bez stawki krajowej) jest w wyjściu CLI, a nie
    cicho pominięta. Okno i strona wołają tę samą funkcję, więc mają ten sam tekst."""
    from types import SimpleNamespace

    from eliczydlo.__main__ import main
    from eliczydlo.klienci import polecenia
    from tests.test_uslugi_rozliczenie_procesy import _zasiej_podmiot

    _cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    oznacz_podmiot(conn)
    conn.close()
    odmowa = (
        "Faktura FV/2026/2 (WDT) idzie do JPK za 2026-11 ze stawką krajową, a program nie ma "
        "stawki dla tego towaru. Pozycja nie wchodzi do JPK, dopóki jej nie wpiszesz: "
        "rejestr-vat stawka-krajowa --faktura 2 --stawka 23|8|5."
    )
    dane = SimpleNamespace(
        p_38_podatek_nalezny=Decimal("0"),
        p_48_podatek_naliczony=Decimal("0"),
        p_51_do_zaplaty=Decimal("0"),
        p_53_nadwyzka_naliczonego=Decimal("0"),
        p_62_do_przeniesienia=Decimal("0"),
        zwrot_termin=None,
        odmowy_pozycji=(odmowa,),
    )
    monkeypatch.setattr(
        polecenia,
        "generuj_jpk_v7m",
        lambda *a, **k: SimpleNamespace(
            okres="2026-11", sciezka_xml=tmp_path / "JPK_V7M_2026-11.xml", dane=dane
        ),
    )

    assert main(["--config", str(tmp_path / "config.toml"), "jpk", "v7m", "--okres", "2026-11"]) == 0
    assert f"OSTRZEŻENIE: pozycja nie weszła do JPK: {odmowa}" in capsys.readouterr().out


def test_cli_jpk_v7k_pokazuje_pozycje_poza_jpk(tmp_path, capsys, monkeypatch):
    from types import SimpleNamespace

    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import jpk as uslugi_jpk
    from tests.test_uslugi_rozliczenie_procesy import _zasiej_podmiot

    _cfg, conn = _zasiej_podmiot(tmp_path, "kwartalna")
    oznacz_podmiot(conn)
    conn.close()
    odmowa = "Faktura FV/2026/3 (EKS) idzie do JPK za 2026-10 ze stawką krajową, a program nie ma stawki."
    monkeypatch.setattr(
        uslugi_jpk,
        "generuj_v7k",
        lambda *a, **k: SimpleNamespace(
            okres="2026-10",
            kwartal=4,
            z_deklaracja=False,
            ostrzezenie="",
            sciezka_xml=tmp_path / "JPK_V7K_2026-10.xml",
            dane=SimpleNamespace(kwartal_dane=SimpleNamespace(odmowy_pozycji=(odmowa,))),
        ),
    )

    assert main(["--config", str(tmp_path / "config.toml"), "jpk", "v7k", "--okres", "2026-10"]) == 0
    assert f"OSTRZEŻENIE: pozycja nie weszła do JPK: {odmowa}" in capsys.readouterr().out
