"""WNT, import towarów art. 33a i dowody wywozu (WDT, eksport) w JPK_V7M i VAT-UE.

Każda kwota jest policzona ręcznie w komentarzu: kurs i stawka z testu, rachunek
z przepisu. Testy sprawdzają obserwowalny skutek: wiersz JPK, element XML po
walidacji XSD, odmowę z kodem.

Dane testowe są zmyślone: numery VAT UE bez sumy kontrolnej (schema ich nie
sprawdza), NIP testowy z conftest.
"""

from __future__ import annotations

import json

import shutil
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError, VatUeError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7k
from eliczydlo.jpk import v7m
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import towary_ue as uslugi_towary_ue
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.vat_ue import dane as vat_dane
from eliczydlo.vat_ue import xml as vat_xml
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_jpk_v7m import _zapisz_config

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd"
_OKRES = "2026-09"
_WYTWORZONO = datetime(2026, 10, 20, 8, 0, 0)


@pytest.fixture
def cfg_i_baza_bez_profilu(tmp_path):
    """Baza bez profilu VAT. Bez profilu wywóz za okres z nieznaną metodą JPK odmawia (`nabycie.wywoz_do_okresu`),
    więc tę fiksturę biorą tylko testy, które same zakładają profil, albo badają jego brak."""
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def cfg_i_baza(cfg_i_baza_bez_profilu):
    """Scena roku: podatnik czynny, metoda miesięczna od 1.01.2026. Testy z profilem kwartalnym albo własnym profilem
    biorą `cfg_i_baza_bez_profilu`, bo profil nakładający się z tym odmawia zapisu."""
    cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn)
    return cfg, conn


def _wnt(
    conn,
    *,
    dowod: str = "DE-FV/2026/9",
    nr_vat: str = "DE123456789",
    kwota: str = "1000",
    potwierdzono_korekte_jpk: bool = False,
    kurs: Decimal = Decimal("4.30"),
    stawka: str = "23",
    data_zaplaty: date | None = None,
):
    """WNT z 10.09.2026, domyślnie 1000 EUR po kursie 4,30 (fikstura NBP, bez sieci)."""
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
        stawka_vat=stawka,
        prawo_do_odliczenia="pelne",
        kurs=kurs,
        tabela_nbp="173/A/NBP/2026",
        srodek_trwaly=False,
        potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
        data_zaplaty=data_zaplaty,
    )


_PROCENT_VAT_KRAJOWY = {"23": Decimal("0.23"), "8": Decimal("0.08"), "5": Decimal("0.05")}


def _vat_pozycji(stawka: str, netto: Decimal) -> Decimal:
    """Kwota VAT pozycji: stawka krajowa z netto, 0 dla stawek bez podatku (0 WDT, 0 EX, np I, np II)."""
    if stawka not in _PROCENT_VAT_KRAJOWY:
        return Decimal("0.00")
    return (netto * _PROCENT_VAT_KRAJOWY[stawka]).quantize(Decimal("0.01"))


def _faktura(
    conn,
    nr: int,
    *,
    data: str,
    nabywca_nip: str = "123456789",
    kod: str = "DE",
    pozycje: tuple[tuple[str, str], ...] = (("0 WDT", "1000.00"),),
    offline_przypadek: str | None = None,
    offline: bool = False,
) -> int:
    """Faktura sprzedaży z pozycjami zasilona rejestrem tak jak w produkcji.

    Numer KSeF ma postać ze schemy JPK (NIP-RRRRMMDD-HEX-HEX-HEX), bo JPK
    przechodzi walidację XSD; zmyślony NIP sprzedawcy, bez sumy kontrolnej.
    `offline_przypadek` daje fakturę offline bez numeru KSeF (status `offline`), jak po
    wystawieniu w trybie awaryjnym."""
    numer = f"FV/2026/{nr}"
    # Offline bez przypadku (offline24) to faktura bez numeru KSeF, tak jak awaria i komunikat.
    czy_offline = offline or offline_przypadek is not None
    nr_ksef = None if czy_offline else f"1122003017-{data.replace('-', '')}-ABCDEF-123456-{nr:02X}"
    status = "offline" if czy_offline else "przyjeta"
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, tryb_wystawienia, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik, offline_przypadek
        ) VALUES (?, 2026, ?, ?, ?, '1122003017', ?, 'Kontrahent', 'ul. Testowa 1',
                  'vat', '0', '0', '0', ?, ?, ?, ?, 'vat_ue', 0, ?)
        """,
        (
            numer, nr, data, data, nabywca_nip, status,
            "offline" if czy_offline else "online", nr_ksef, kod, offline_przypadek,
        ),
    )
    faktura_id = cur.lastrowid
    for lp, (stawka, netto) in enumerate(pozycje, start=1):
        # Rejestr czyta kwotę VAT z pozycji, więc 23 % z 1000 zł musi być zapisane jako 230 zł.
        vat = _vat_pozycji(stawka, Decimal(netto))
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto
            ) VALUES (?, ?, 'Dostawa', '1', 'szt', ?, ?, ?, ?, ?)
            """,
            (faktura_id, lp, netto, netto, stawka, str(vat), str(Decimal(netto) + vat)),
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
    assert (wiersz.kod_kraju_tin, wiersz.nr_kontrahenta, wiersz.znacznik) == ("DE", "123456789", "BFK")
    assert dane.zakup[0].nr_dostawcy == "123456789"
    assert dane.zakup[0].imp is False


def test_wnt_w_deklaracji_v7m_przechodzi_xsd(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wnt(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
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
        kwota=Decimal("7400"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    # Podstawa 7400,00 zł z dokumentu celnego; 23 % z 7400 = 1702,00 zł (K_26 = K_43).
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

    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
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
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO)
    assert _pola_xml(wynik.xml_bytes)["P_21"] == "1000"


def test_wdt_50000_styczen_2027_dowod_10_03_korekta_w_styczniu_bez_marca(cfg_i_baza):
    # Przykład z wniosku: WDT 50 000 zł z 15.01.2027, miesięcznie, dowód 10.03.2027.
    # Termin za styczeń: 25.02.2027 (czwartek). Termin za luty: 25.03.2027. Termin za marzec: 25.04.2027
    # wypada w niedzielę, więc 26.04.2027 (art. 12 § 5 OP). Dowód przyszedł po terminie za styczeń,
    # a przed terminem za marzec, czyli dokładnie w warunku art. 42 ust. 12a i 12 pkt 2.
    # Art. 42 ust. 12a: 0 % wraca do stycznia korektą (P_21 = 50 000 zł), a marzec nie dostaje dostawy.
    cfg, conn = cfg_i_baza
    assert nabycie.termin_deklaracji("2027-01") == date(2027, 2, 25)
    assert nabycie.termin_deklaracji("2027-03") == date(2027, 4, 26)
    faktura = _faktura(conn, 2, data="2027-01-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "50000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 3, 10), dokument="CMR 2/2027",
        dzisiaj=date(2027, 3, 10),
    )
    assert jpk_dane.zbierz(conn, "2027-01").k_21 == Decimal("50000.00")
    assert jpk_dane.zbierz(conn, "2027-03").k_21 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2027-03").k_19 == Decimal("0")
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2027, 3, 10)) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    assert "za 2027-01" in korekty[0].komunikat
    assert "za 2027-03" not in korekty[0].komunikat


def test_wdt_50000_styczen_2027_dowod_po_marcu_korekta_stycznia_i_marca(cfg_i_baza):
    # Przykład: WDT 50 000 zł z 15.01.2027, JPK miesięczny, dowód 10.05.2027. Termin za styczeń 25.02.2027,
    # za marzec 26.04.2027 (25.04 to niedziela). Przed dowodem marzec wykazuje stawkę 23 % (art. 42 ust. 12 pkt 2):
    # K_19 50 000 zł, K_20 11 500 zł (50 000 × 23 %). Dowód po terminie za marzec: 0 % wraca do stycznia
    # korektą (art. 42 ust. 12a, P_21 50 000 zł), a korekta marca usuwa stawkę krajową, żeby dostawa była
    # wykazana raz.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 2, data="2027-01-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "50000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    assert jpk_dane.zbierz(conn, "2027-03").k_19 == Decimal("50000.00")
    assert jpk_dane.zbierz(conn, "2027-03").k_20 == Decimal("11500.00")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 5, 10), dokument="CMR 3/2027",
        dzisiaj=date(2027, 5, 10),
    )
    assert jpk_dane.zbierz(conn, "2027-01").k_21 == Decimal("50000.00")
    assert jpk_dane.zbierz(conn, "2027-03").k_19 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2027-03").k_20 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2027-03").k_21 == Decimal("0")
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2027, 5, 10)) if p.rodzaj_pozycji == "korekta"]
    # Styczeń to miesiąc powstania WDT: VAT-UE za niego, a jeśli już była złożona, korekta VAT-UEK. Marzec tylko JPK.
    assert [p.naprawa for p in korekty] == [
        "złóż korektę JPK za 2027-01; złóż VAT-UE za 2027-01, a jeśli była już złożona, korektę VAT-UEK za 2027-01",
        "złóż korektę JPK za 2027-03",
    ]
    assert "za 2027-03" not in korekty[0].komunikat
    assert "za 2027-01" in korekty[0].komunikat


def test_skrzynka_dowod_wdt_po_terminie_wskazuje_vat_ue_nie_tylko_korekte(cfg_i_baza):
    # WDT 50 000 zł z 15.01.2027, miesięcznie, dowód 10.05.2027. Zakładamy, że VAT-UE za styczeń nie została złożona:
    # bez dowodu WDT nie weszła do informacji. Skrzynka ma więc wskazać złożenie VAT-UE za styczeń, a nie tylko
    # korektę VAT-UEK, która wymaga złożonej informacji. Marzec dostaje tylko korektę JPK.
    cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 2, data="2027-01-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "50000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 5, 10), dokument="CMR 3/2027",
        dzisiaj=date(2027, 5, 10),
    )
    # Publiczna skrzynka, nie prywatna funkcja: sprawdza, czy źródło „Wywóz towarów UE” jest podpięte.
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 5, 10))
    assert "Wywóz towarów UE" not in [nazwa for nazwa, _komunikat in skrzynka.bledy_zrodel]
    naprawy = [p.naprawa for p in skrzynka.pozycje if p.identyfikator.startswith("wywoz:")]
    assert sorted(naprawy) == sorted(
        [
            "złóż korektę JPK za 2027-01; złóż VAT-UE za 2027-01, a jeśli była już złożona, korektę VAT-UEK za 2027-01",
            "złóż korektę JPK za 2027-03",
        ]
    )


def test_wdt_bez_dowodu_i_stawki_ma_pozycje_brak_stawki_w_skrzynce(cfg_i_baza):
    # WDT 1000 zł z 15.09.2026, bez dowodu i bez stawki krajowej: dostawa wykazana w listopadzie. Termin za
    # listopad 2026 to 28.12.2026: 25.12 to święto (piątek), 26.12 sobota i święto, 27.12 niedziela (art. 12 § 5 OP).
    # Pozycja brak_stawki ma ten termin i polecenie rejestr-vat stawka-krajowa. Usunięcie bloku `if bez_stawki:`
    # w brakujace_wywozu musi ją zabić, zarówno w funkcji, jak i w publicznej skrzynce.
    cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    dzisiaj = date(2026, 12, 1)

    brak = [p for p in nabycie.brakujace_wywozu(conn, dzisiaj) if p.rodzaj_pozycji == "brak_stawki"]
    assert len(brak) == 1
    assert brak[0].termin == date(2026, 12, 28)
    assert "rejestr-vat stawka-krajowa" in brak[0].naprawa

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    pozycje = [p for p in skrzynka.pozycje if p.identyfikator == f"wywoz:{faktura}:brak_stawki"]
    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2026, 12, 28)
    assert "rejestr-vat stawka-krajowa" in pozycje[0].naprawa


def test_vat_ue_nie_odmawia_wierszem_bez_prawa_do_odliczenia(cfg_i_baza):
    # Prawo do odliczenia dotyczy K_43, nie VAT-UE grupy 2: WNT sprzed migracji 0206 wchodzi do VAT-UE.
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = NULL, vat_do_odliczenia_pln = NULL")
    conn.commit()
    assert len(vat_dane.zbierz(conn, _OKRES).pozycje) == 1


def test_wdt_dowod_po_terminie_okresu_powstania_korekta_we_wrzesniu(cfg_i_baza):
    # Dowód 20.11.2026 przyszedł po terminie za wrzesień (26.10.2026), ale przed terminem za listopad
    # (28.12.2026). Art. 42 ust. 12a: 0 % wraca do okresu powstania obowiązku korektą. W listopadzie
    # dostawy nie ma, bo warunek z ust. 12 pkt 2 nie zachodzi: dowód przyszedł przed tym terminem.
    cfg, conn = cfg_i_baza
    assert nabycie.termin_deklaracji("2026-11") == date(2026, 12, 28)
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 11, 20), dokument="CMR 17/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2026-10").k_21 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2026-11").k_21 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2026-11").k_19 == Decimal("0")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, "2026-09", data_wytworzenia=_WYTWORZONO)
    assert _pola_xml(wynik.xml_bytes)["P_21"] == "1000"
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 11, 20)) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    assert "za 2026-09" in korekty[0].komunikat
    assert "za 2026-11" not in korekty[0].komunikat
    assert korekty[0].naprawa == (
        "złóż korektę JPK za 2026-09; złóż VAT-UE za 2026-09, a jeśli była już złożona, korektę VAT-UEK za 2026-09"
    )


def test_wdt_bez_dowodu_wykazany_ze_stawka_krajowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-11")
    # Dostawa 1000 zł po stawce krajowej 23 %: 1000 x 23 % = 230,00 zł (art. 41 ust. 1 ustawy o VAT).
    assert dane.k_19 == Decimal("1000.00")
    assert dane.k_20 == Decimal("230.00")
    assert dane.k_21 == Decimal("0")
    assert dane.odmowy_pozycji == ()
    assert jpk_dane.zbierz(conn, "2026-09").k_19 == Decimal("0")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-11", Decimal("0"))
    pola = _pola_xml(v7m.generuj(conn, cfg, "2026-11", data_wytworzenia=_WYTWORZONO).xml_bytes)
    assert pola["P_19"] == "1000"
    assert pola["P_20"] == "230"


def test_zmiana_z_kwartalnej_na_miesieczna_dostawa_bez_dowodu_wypada_raz_w_czerwcu(cfg_i_baza_bez_profilu):
    # WDT 1000 zł z 10.01.2027 bez dowodu, stawka krajowa 23 %. Do 31.03.2027 podatnik rozlicza się kwartalnie,
    # od 1.04.2027 miesięcznie. Metoda okresu powstania obowiązku (styczeń w kwartale I) wykazuje dostawę w kolejnym
    # kwartale, czyli w czerwcu. Metoda czerwca (miesięczna) tego nie zmienia. Bez poprawki czerwiec nie wykazuje
    # niczego, bo kwartalność bierze się z okresu pliku, a nie z wiersza.
    # 1000 x 23 % = 230,00 zł.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 4, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        metoda_kasowa=False,
    )
    faktura = _faktura(conn, 1, data="2027-01-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    assert jpk_dane.zbierz(conn, "2027-06").k_19 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2027-06").k_20 == Decimal("230.00")
    assert jpk_dane.zbierz(conn, "2027-03").k_19 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2027-04").k_19 == Decimal("0")


def test_zmiana_z_miesiecznej_na_kwartalna_dostawa_bez_dowodu_wypada_raz_w_grudniu(cfg_i_baza):
    # WDT 1000 zł z 10.10.2026 bez dowodu, stawka krajowa 23 %. Do 31.12.2026 podatnik rozlicza się miesięcznie,
    # od 1.01.2027 kwartalnie. Metoda miesięczna wykazuje dostawę w grudniu (październik + 2 miesiące). Kwartalna
    # metoda marca 2027 nie może jej wykazać drugi raz. Bez poprawki marzec wykazuje 1000 zł, bo metoda bierze się
    # z okresu pliku (kwartalny), a dostawa wypada z metody miesięcznej.
    # 1000 x 23 % = 230,00 zł.
    _cfg, conn = cfg_i_baza
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        metoda_kasowa=False,
    )
    faktura = _faktura(conn, 1, data="2026-10-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    assert jpk_dane.zbierz(conn, "2026-12").k_19 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2026-12").k_20 == Decimal("230.00")
    assert jpk_dane.zbierz(conn, "2026-10").k_19 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2027-03").k_19 == Decimal("0")


def test_wdt_bez_stawki_krajowej_zostaje_odmowa_pozycji_z_numerem_i_komenda(cfg_i_baza):
    # WDT 1000,00 z 15.09.2026 bez dowodu wchodzi ze stawką krajową za listopad (art. 42 ust. 12 pkt 2).
    # Bez stawki dostawa nie znika po cichu: dane za listopad niosą odmowę z numerem i komendą, a pliku nie tworzy się.
    cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    _faktura(conn, 2, data="2026-11-05", nabywca_nip="123456789", kod="PL", pozycje=(("23", "500.00"),))
    numer = conn.execute(
        "SELECT dowod_sprzedazy FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura,)
    ).fetchone()[0]
    dane = jpk_dane.zbierz(conn, "2026-11")
    # Pozostała sprzedaż za listopad zostaje w danych; odmowa dotyczy tylko WDT bez stawki.
    assert dane.k_19 == Decimal("500.00")
    assert len(dane.odmowy_pozycji) == 1
    assert "rejestr-vat stawka-krajowa --faktura" in dane.odmowy_pozycji[0]
    assert numer in dane.odmowy_pozycji[0]
    # VAT-UE za listopad nie niesie stawki krajowej, więc tam brak stawki nie odmawia.
    assert vat_dane.zbierz(conn, "2026-11") is not None
    # Stawka 23 % dla pozycji: listopad to dostawa 1000,00 (VAT 230,00) i sprzedaż 500,00 (VAT 115,00).
    # SC1: bez stawki usługa JPK odmawia przed zapisem. Pliku nie ma, więc nie powstaje wiersz deklaracji za listopad.
    deklaracje_przed = conn.execute(
        "SELECT COUNT(*) FROM jpk_v7m_deklaracja WHERE okres = ?", ("2026-11",)
    ).fetchone()[0]
    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-11", kontekst=kontekst_testowy())
    assert blad.value.kod == "jpk.brak_stawki_krajowej"
    assert numer in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM jpk_v7m_deklaracja WHERE okres = ?", ("2026-11",)
    ).fetchone()[0] == deklaracje_przed

    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-11")
    assert (dane.k_19, dane.k_20) == (Decimal("1500.00"), Decimal("345.00"))
    assert dane.odmowy_pozycji == ()


def test_wdt_dowod_po_terminie_daje_korekte_za_okres_powstania(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 1, 12), dokument="CMR 17/2026",
        dzisiaj=date(2027, 1, 12),
    )
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2027, 1, 12)) if p.rodzaj_pozycji == "korekta"]
    # Dwie korekty: 0 % za wrzesień (art. 42 ust. 12a) i usunięcie stawki krajowej z listopada.
    assert len(korekty) == 2
    # Art. 42 ust. 12a: WDT wraca do okresu powstania obowiązku, a nie do okresu otrzymania.
    assert "za 2026-09" in korekty[0].komunikat
    assert "za 2026-11" not in korekty[0].komunikat
    assert "za 2026-11" in korekty[1].komunikat
    # Dostawa jest wykazana raz: 0 % we wrześniu, a w listopadzie nic (art. 42 ust. 12a, ust. 12 pkt 2).
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2026-11").k_19 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2026-11").k_21 == Decimal("0")


def test_eksport_dowod_po_terminie_korekta_w_okresie_otrzymania(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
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


def test_vat_ue_wdt_z_dowodem_po_terminie_idzie_za_okres_powstania(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 11, 20), dokument="CMR 17/2026"
    )
    # Informacja VAT-UE idzie za ewidencją: dowód po terminie za wrzesień wraca do września korektą
    # (art. 42 ust. 12a), a listopad nie dostaje WDT.
    assert vat_dane.zbierz(conn, "2026-09").pozycje == {("WDT", "DE", "123456789", 1): 1000}
    assert vat_dane.zbierz(conn, "2026-11").pozycje == {}


def test_stawka_krajowa_spoza_23_8_5_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="0", cena="netto")
    assert blad.value.kod == "rejestr_vat.stawka_krajowa"
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0


def _pozycje_id(conn, faktura: int) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp", (faktura,)
    ).fetchall()]


def test_stawka_krajowa_skrot_zapisuje_kazda_pozycje_wywozu(cfg_i_baza):
    # Skrót „jedna stawka dla faktury” wpisuje 23 % przy każdej z dwóch pozycji 0 WDT po 1000 zł:
    # K_19 = 2000 zł, K_20 = 2000 x 23 % = 460 zł (art. 41 ust. 1 ustawy o VAT).
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        2,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="DE",
        pozycje=(("0 WDT", "1000.00"), ("0 WDT", "1000.00")),
    )
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-11")
    assert dane.k_19 == Decimal("2000.00")
    assert dane.k_20 == Decimal("460.00")
    assert dane.odmowy_pozycji == ()
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 2


def test_stawki_pozycji_eksportu_kazda_w_swojej_stawce(cfg_i_baza):
    # Dwie pozycje eksportu po 1000 zł: 5 % (K_15, K_16) i 23 % (K_19, K_20). Bez dowodu do terminu za październik
    # każda idzie ze swoją stawką: 1000 x 5 % = 50 zł, 1000 x 23 % = 230 zł. Dostawa to jedna faktura, więc
    # w JPK jest jeden wiersz z czterema kwotami K.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        4,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="US",
        pozycje=(("0 EX", "1000.00"), ("0 EX", "1000.00")),
    )
    poz = _pozycje_id(conn, faktura)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji={poz[0]: "5", poz[1]: "23"}, cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-10")
    assert (dane.k_15, dane.k_16) == (Decimal("1000.00"), Decimal("50.00"))
    assert (dane.k_19, dane.k_20) == (Decimal("1000.00"), Decimal("230.00"))
    assert dane.odmowy_pozycji == ()


def test_stawka_bez_pelnego_wpisu_odmawia_bez_zapisu(cfg_i_baza):
    # Art. 42 ust. 12 pkt 1 i 2 ustawy o VAT: stawka zależy od towaru. Druga pozycja nie dostaje stawki od pierwszej:
    # program odmawia, a faktura nie dostaje żadnego wpisu.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        2,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="US",
        pozycje=(("0 EX", "1000.00"), ("0 EX", "1000.00")),
    )
    poz = _pozycje_id(conn, faktura)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji={poz[0]: "23"}, cena="netto")
    assert blad.value.kod == "rejestr_vat.stawka_krajowa_brak_pozycji"
    assert f"id={poz[1]}" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0


def test_stawka_podana_dwa_razy_albo_wcale_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    poz = _pozycje_id(conn, faktura)
    with pytest.raises(NieprawidloweDaneError) as bez:
        nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, cena="netto")
    assert bez.value.kod == "rejestr_vat.stawka_krajowa_wejscie"
    with pytest.raises(NieprawidloweDaneError) as oba:
        nabycie.zapisz_stawke_krajowa(
            conn, faktura_sprzedazy_id=faktura, cena="netto", stawka_vat="23", stawki_pozycji={poz[0]: "23"}
        )
    assert oba.value.kod == "rejestr_vat.stawka_krajowa_wejscie"
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0


def test_brak_stawki_krajowej_mowi_co_wpisac_i_nic_nie_zapisuje(cfg_i_baza):
    # Pusty wybór w oknie i na stronie przechodzi do usługi bez stawki. Komunikat ma mówić, czego brakuje,
    # a nie to, że podano dwa wejścia naraz.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, cena="netto")
    assert blad.value.kod == "rejestr_vat.stawka_krajowa_wejscie"
    assert "Brak stawki krajowej" in str(blad.value)
    assert "nie oba naraz" not in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0


def test_cena_brutto_wyciaga_podstawe_z_kwoty_z_podatkiem(cfg_i_baza):
    # Eksport 1230 zł, a nabywca płaci 1230 zł razem z podatkiem 23 %. Podstawa: 1230 x 100 / 123 = 1000 zł,
    # VAT: 1230 - 1000 = 230 zł (art. 29a ust. 6 pkt 1 ustawy o VAT). Przy cenie netto byłoby 1230 i 282,90 zł.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "1230.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, cena="brutto", stawka_vat="23")
    dane = jpk_dane.zbierz(conn, "2026-10")
    assert (dane.k_19, dane.k_20) == (Decimal("1000.00"), Decimal("230.00"))


def test_bez_ceny_netto_albo_brutto_nic_nie_zapisuje(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "1230.00"),))
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, cena=None, stawka_vat="23")
    assert blad.value.kod == "rejestr_vat.stawka_krajowa_cena"
    assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0


def _ustaw_wiersz_k22(conn, faktura: int, kwota: str) -> None:
    """Wiersz faktury rozliczeniowej (ROZ) niesie resztę po zaliczkach. Rejestr liczy ją z XML faktury; tu wpisuję
    tę samą liczbę wprost, żeby test sprawdzał, co program robi z wierszem."""
    conn.execute("UPDATE rejestr_vat_sprzedaz SET k_22 = ? WHERE faktura_sprzedazy_id = ?", (kwota, faktura))
    conn.commit()


def test_roz_eksport_liczy_reszte_po_zaliczce_nie_cala_pozycje(cfg_i_baza):
    # Eksport 1000 zł (jedna pozycja 0 EX), zaliczka 400 zł na stawce 0 (K_13), rozliczenie na resztę 600 zł.
    # Wiersz rejestru ma K_22 = 600 zł. Dostawa bez dowodu idzie ze stawką 23 %: 600 x 23 % = 138 zł (K_19, K_20).
    # Przed poprawką liczyła pełne 1000 zł: K_19 = 1000, K_20 = 230 (art. 106f ust. 3 ustawy o VAT).
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 5, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "1000.00"),))
    _ustaw_wiersz_k22(conn, faktura, "600.00")
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-10")
    assert (dane.k_19, dane.k_20) == (Decimal("600.00"), Decimal("138.00"))


def test_roz_dwie_stawki_dziela_reszte_proporcja_netto_grosz_w_ostatniej(cfg_i_baza):
    # Dwie pozycje 0 EX: 100 zł na stawce 5 % i 200 zł na 23 %. Wiersz ROZ niesie resztę 100 zł.
    # Podstawa 5 %: 100 x 100/300 = 33,33 zł (33,333... zaokrąglone w dół). Reszta 66,67 zł idzie na 23 %.
    # VAT 5 %: 33,33 x 5 % = 1,6665 zł -> 1,67 zł. VAT 23 %: 66,67 x 23 % = 15,3341 zł -> 15,33 zł.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        6,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="US",
        pozycje=(("0 EX", "100.00"), ("0 EX", "200.00")),
    )
    _ustaw_wiersz_k22(conn, faktura, "100.00")
    poz = _pozycje_id(conn, faktura)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji={poz[0]: "5", poz[1]: "23"}, cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-10")
    assert (dane.k_15, dane.k_16) == (Decimal("33.33"), Decimal("1.67"))
    assert (dane.k_19, dane.k_20) == (Decimal("66.67"), Decimal("15.33"))


def test_lista_pozycji_wywozu_podaje_id_nazwe_i_netto_i_stan_stawki(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        7,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="US",
        pozycje=(("0 EX", "1000.00"), ("0 EX", "500.00")),
    )
    poz = _pozycje_id(conn, faktura)
    tekst = nabycie.opis_pozycji_wywozu(conn, faktura)
    assert f"id={poz[0]} | Dostawa | netto 1000.00 PLN | brak stawki" in tekst
    assert f"id={poz[1]} | Dostawa | netto 500.00 PLN | brak stawki" in tekst
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji={poz[0]: "5", poz[1]: "23"}, cena="netto")
    tekst = nabycie.opis_pozycji_wywozu(conn, faktura)
    assert f"id={poz[0]} | Dostawa | netto 1000.00 PLN | stawka 5 %" in tekst
    assert f"id={poz[1]} | Dostawa | netto 500.00 PLN | stawka 23 %" in tekst
    assert "brak stawki" not in tekst


def test_lista_pozycji_dla_faktury_bez_dostawy_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 8, data="2026-09-15", nabywca_nip="123456789", kod="PL", pozycje=(("23", "500.00"),))
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.opis_pozycji_wywozu(conn, faktura)
    assert blad.value.kod == "rejestr_vat.stawka_krajowa_faktura"


def test_stawka_do_potwierdzenia_eksportu_odmawia_jpk_i_nie_wchodzi_do_vat_ue(cfg_i_baza):
    # Stan po migracji 0285: stara jedna stawka 23 przeszła na dwie pozycje 0 EX z flagą do potwierdzenia.
    # Dopóki nie jest potwierdzona, JPK za okres odmawia z poleceniem potwierdzenia: bez tej dostawy podatek
    # należny byłby zaniżony. Eksport nie wchodzi do VAT-UE (art. 100 ust. 1 ustawy o VAT), więc VAT-UE o nim
    # nie wspomina. Dostawa 2 x 1000 zł na 23 %: po potwierdzeniu K_19 = 2000 zł, K_20 = 460 zł.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        9,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="US",
        pozycje=(("0 EX", "1000.00"), ("0 EX", "1000.00")),
    )
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    conn.execute("UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1")
    conn.commit()

    dane = jpk_dane.zbierz(conn, "2026-10")
    assert dane.k_19 == Decimal("0")
    assert len(dane.odmowy_pozycji) == 1
    assert "nie potwierdzisz" in dane.odmowy_pozycji[0]
    assert f"--faktura {faktura} --stawka 23" in dane.odmowy_pozycji[0]

    wywoz, uwagi_vat_ue = nabycie.wywoz_do_okresu(conn, "2026-10", dla_jpk=False)
    assert wywoz == ()
    assert uwagi_vat_ue == ()
    oczekuje = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "potwierdzenie_stawki"]
    assert [p.termin for p in oczekuje] == [date(2026, 11, 25)]
    assert "--stawka 23" in oczekuje[0].naprawa

    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-10")
    assert (dane.k_19, dane.k_20) == (Decimal("2000.00"), Decimal("460.00"))
    assert dane.odmowy_pozycji == ()
    assert not [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "potwierdzenie_stawki"]


def test_potwierdzenie_roznych_stawek_podaje_pozycje_i_jego_wykonanie_zostawia_stawki(cfg_i_baza):
    # Dwie pozycje 0 WDT tej samej dostawy: 1000,00 zł ze stawką krajową 23 % i 500,00 zł ze stawką 8 %. Po migracji 0341
    # obie czekają na potwierdzenie, bo stawki wpisano bez pytania o cenę. Podpowiedź ma wymienić każdą pozycję z jej
    # stawką. `--stawka 23` zmieniłoby drugą pozycję na 23 %, więc wykonanie podpowiedzi ma zostawić 23 % i 8 %.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 11, data="2026-09-15", pozycje=(("0 WDT", "1000.00"), ("0 WDT", "500.00")))
    a, b = _pozycje_id(conn, faktura)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji={a: "23", b: "8"}, cena="netto")
    conn.execute("UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1")
    conn.commit()

    oczekuje = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "potwierdzenie_stawki"]
    assert len(oczekuje) == 1
    assert "bez pytania o cenę" in oczekuje[0].komunikat
    assert "przeniesion" not in oczekuje[0].komunikat
    assert f"--pozycja {a}=23 --pozycja {b}=8 --cena netto|brutto" in oczekuje[0].naprawa
    assert "--stawka" not in oczekuje[0].naprawa

    # Podpowiedź czytana jak przez człowieka: pary ID=STAWKA z tokenów, cena netto z wyboru.
    podpowiedz = {int(k): v for k, v in (token.split("=") for token in oczekuje[0].naprawa.split() if "=" in token)}
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji=podpowiedz, cena="netto")
    stawki = dict(conn.execute("SELECT pozycja_faktury_id, stawka_vat FROM stawka_krajowa_pozycji").fetchall())
    assert stawki == {a: "23", b: "8"}
    assert not [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "potwierdzenie_stawki"]


def test_stawka_do_potwierdzenia_wdt_zostaje_uwaga_w_vat_ue_bez_slowa_o_jpk(cfg_i_baza):
    # WDT 1000 zł z 15.09.2026 bez dowodu wchodzi ze stawką krajową za listopad (art. 42 ust. 12 pkt 2). Stawka
    # przeniesiona migracją 0285 nie jest potwierdzona: JPK za listopad ma odmowę z poleceniem potwierdzenia, a VAT-UE
    # za listopad niesie uwagę o WDT, bo VAT-UE nie niesie stawki krajowej (art. 100 ust. 1 pkt 1 ustawy o VAT).
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    conn.execute("UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1")
    conn.commit()

    odmowy = jpk_dane.zbierz(conn, "2026-11").odmowy_pozycji
    assert len(odmowy) == 1
    assert "nie potwierdzisz" in odmowy[0]

    wywoz, uwagi_vat_ue = nabycie.wywoz_do_okresu(conn, "2026-11", dla_jpk=False)
    assert wywoz == ()
    assert len(uwagi_vat_ue) == 1
    assert "nie wchodzi do informacji VAT-UE za 2026-11" in uwagi_vat_ue[0]
    assert "JPK" not in uwagi_vat_ue[0]


def _kurs_malego_podatnika_2026(conn) -> None:
    """Limit VAT roku 2026 liczy się potwierdzonym kursem (art. 2 pkt 25 ustawy o VAT), a bez niego JPK_V7K z obrotem
    odmawia. Kurs 4,2000 z 1.10.2025: 2 000 000 euro × 4,2000 = 8 400 000 zł."""
    conn.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2026, '2025-10-01', '4.2000', '193/A/NBP/2025', '2025-10-01')"
    )
    conn.commit()


def test_eksport_kwartalny_bez_dowodu_odmawia_tylko_pliku_z_deklaracja(cfg_i_baza_bez_profilu):
    # Eksport 2000,00 zł z 15.09.2026, bez dowodu, stawka do potwierdzenia. Kwartalnie dostawa bez dowodu wchodzi ze
    # stawką krajową w następnym kwartale, czyli za grudzień (`wykazania`). Plik za październik i listopad niesie tylko
    # własną ewidencję, w której eksportu nie ma, więc powstaje. Plik za grudzień niesie deklarację kwartalną, a ta
    # sumuje cały kwartał, więc niesie odmowę z poleceniem potwierdzenia. VAT-UE za grudzień nie wspomina eksportu.
    cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _kurs_malego_podatnika_2026(conn)
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    conn.execute("UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1")
    conn.commit()
    dowod = conn.execute(
        "SELECT dowod_sprzedazy FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura,)
    ).fetchone()[0]

    # Po jednej krajowej sprzedaży 500,00 zł w październiku i listopadzie: ewidencja każdego pliku ma własny wiersz.
    _faktura(conn, 4, data="2026-10-05", nabywca_nip="123456789", kod="PL", pozycje=(("23", "500.00"),))
    _faktura(conn, 5, data="2026-11-05", nabywca_nip="123456789", kod="PL", pozycje=(("23", "500.00"),))
    for okres in ("2026-10", "2026-11"):
        _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
        wynik = v7k.generuj(conn, cfg, okres, data_wytworzenia=datetime(2027, 1, 20, 8, 0, 0))
        assert WalidatorXSD(_XSD / "JPK_V7K(3)_schemat.xsd").waliduj(wynik.xml_bytes).ok is True
        assert wynik.z_deklaracja is False
        assert wynik.dane.miesiac.k_19 == Decimal("500.00")
        assert wynik.dane.miesiac.k_22 == Decimal("0")
        assert wynik.dane.odmowy_pliku == ()

    odmowy = jpk_dane.zbierz_kwartal(conn, "2026-12", cfg=cfg).odmowy_pliku
    assert len(odmowy) == 1
    assert dowod in odmowy[0]
    assert "nie potwierdzisz" in odmowy[0]

    # SC1: plik za grudzień z odmową nie powstaje. Usługa zatrzymuje się przed zapisem, więc wiersz deklaracji za
    # grudzień nie przybywa.
    deklaracje_przed = conn.execute(
        "SELECT COUNT(*) FROM jpk_v7k_deklaracja WHERE okres = ?", ("2026-12",)
    ).fetchone()[0]
    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-12", kontekst=kontekst_testowy())
    assert blad.value.kod == "jpk.brak_stawki_krajowej"
    assert dowod in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM jpk_v7k_deklaracja WHERE okres = ?", ("2026-12",)
    ).fetchone()[0] == deklaracje_przed

    stan = vat_dane.zbierz(conn, "2026-12")
    assert not any(dowod in o for o in stan.ostrzezenia)


def test_wysylka_v7k_bez_stawki_krajowej_odmawia_przed_proba(cfg_i_baza_bez_profilu):
    # SD5: plik V7K za grudzień powstaje z całą sprawą (WDT ze stawką), a potem dopisuje się eksport bez stawki.
    # Wysyłka odmawia kodem `jpk.brak_stawki_krajowej` przed wierszem próby i przed bramką: nie ma śladów próby ani wysyłki.
    cfg, conn = cfg_i_baza_bez_profilu
    # Adres bramki jest, a odmowa ma paść przed połączeniem z nim: brak adresu odmawia wcześniej i zasłania tę odmowę.
    cfg.dane_surowe["jpk"]["bramka"] = {"base_url_test": "https://bramka.example.test"}
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    _kurs_malego_podatnika_2026(conn)
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    krajowa = _faktura(conn, 4, data="2026-10-05", nabywca_nip="123456789", kod="PL", pozycje=(("23", "500.00"),))
    # Sprzedaż z miesiąca kwartału bez wpisu w KPiR zatrzymuje wysyłkę inną odmową (`rozliczenie.wysylka_zablokowana`).
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis, "
        "kol9_wartosc_sprzedanych_towarow, kol11_razem_przychod, zrodlo_typ, zrodlo_id) "
        "VALUES (2026, 1, '2026-10', '2026-10-05', 'FV/2026/4', 'sprzedaż', '500.00', '500.00', 'faktura_sprzedazy', ?)",
        (krajowa,),
    )
    conn.commit()
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-12", Decimal("0"))
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-12", kontekst=kontekst_testowy())
    # Eksport dopisany po wygenerowaniu: stawki nie ma, więc plik za grudzień nie może wyjść.
    conn.execute("UPDATE stawka_krajowa_pozycji SET do_potwierdzenia = 1")
    conn.commit()
    przed_proba = conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0]

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.wyslij_v7k_i_zapisz(cfg, conn, "2026-12", srodowisko="test", kontekst=kontekst_testowy())

    assert blad.value.kod == "jpk.brak_stawki_krajowej"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == przed_proba
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_wysylka").fetchone()[0] == 0


def _bez_migracji_0285(_katalog, nazwy):
    # Bez samej 0285: faktury zapisuje dzisiejszy kod, więc potrzebuje kolumn z późniejszych migracji (0340).
    # 0341 zmienia tabelę z 0285, więc też czeka; test sprawdza flagę nadaną przez samą 0285.
    return [nazwa for nazwa in nazwy if nazwa.startswith(("0285_", "0341_"))]


def test_migracja_0285_flaga_potwierdzenia_tylko_dla_faktury_z_kilkoma_pozycjami(tmp_path):
    # Baza bez 0285: stara stawka z 0146 jest jedna na fakturę. Faktura A ma dwie pozycje wywozu, więc obie
    # dostają stawkę 23 z flagą do potwierdzenia. Faktura B ma jedną pozycję, więc dostaje stawkę 8 bez flagi.
    katalog = tmp_path / "migracje"
    shutil.copytree(db.MIGRACJE_DIR, katalog, ignore=_bez_migracji_0285)
    conn = db.polacz(tmp_path / "stara.db")
    try:
        db.migruj(conn, katalog)
        oznacz_podmiot(conn)
        faktura_a = _faktura(
            conn,
            1,
            data="2026-09-15",
            nabywca_nip="123456789",
            kod="US",
            pozycje=(("0 EX", "1000.00"), ("0 EX", "1000.00")),
        )
        faktura_b = _faktura(conn, 2, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "500.00"),))
        conn.execute("INSERT INTO stawka_krajowa_wywozu (faktura_sprzedazy_id, stawka_vat) VALUES (?, '23')", (faktura_a,))
        conn.execute("INSERT INTO stawka_krajowa_wywozu (faktura_sprzedazy_id, stawka_vat) VALUES (?, '8')", (faktura_b,))
        conn.commit()

        shutil.copy(db.MIGRACJE_DIR / "0285_stawka_krajowa_pozycji.sql", katalog)
        db.migruj(conn, katalog)

        wiersze = conn.execute(
            "SELECT p.faktura_id, s.stawka_vat, s.do_potwierdzenia FROM stawka_krajowa_pozycji s "
            "JOIN pozycja_faktury_sprzedazy p ON p.id = s.pozycja_faktury_id ORDER BY p.id"
        ).fetchall()
        assert [tuple(w) for w in wiersze] == [(faktura_a, "23", 1), (faktura_a, "23", 1), (faktura_b, "8", 0)]
    finally:
        conn.close()


def test_parsuj_stawki_pozycji_przyjmuje_separatory_i_odmawia_zlego_zapisu():
    assert nabycie.parsuj_stawki_pozycji("12=23 13=5, 14=8;") == {12: "23", 13: "5", 14: "8"}
    with pytest.raises(NieprawidloweDaneError) as dwa_razy:
        nabycie.parsuj_stawki_pozycji("12=23 12=5")
    assert dwa_razy.value.kod == "rejestr_vat.stawka_krajowa_pozycja"
    with pytest.raises(NieprawidloweDaneError) as zle:
        nabycie.parsuj_stawki_pozycji("dwanascie=23")
    assert zle.value.kod == "rejestr_vat.stawka_krajowa_pozycja"


def test_podpowiedz_stawki_krajowej_ma_cena_i_parsuje_sie_w_biezacym_cli(cfg_i_baza, capsys):
    # Podpowiedz braku stawki krajowej: `--cena` przy każdym zapisie, a różne stawki przez `--pozycja ID=STAWKA`.
    # Sprawdzamy tekst i flagi względem pomocy aktualnego parsera (`--help` kończy się przed otwarciem bazy).
    from eliczydlo.__main__ import main

    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        10,
        data="2026-09-10",
        pozycje=(("0 WDT", "1000.00"), ("0 WDT", "500.00")),
    )
    podpowiedz = nabycie._KOMENDA_STAWKI.format(faktura=faktura)
    assert "--cena netto|brutto" in podpowiedz
    assert "--pozycja ID=23|8|5" in podpowiedz
    assert "--pozycja ID=STAWKA" not in podpowiedz

    with pytest.raises(SystemExit):
        main(["rejestr-vat", "stawka-krajowa", "--help"])
    pomoc = capsys.readouterr().out
    for flaga in ("--faktura", "--cena", "--stawka", "--pozycja"):
        assert flaga in pomoc
        assert flaga in podpowiedz


# Terminy z przepisów: 26.10.2026 (za wrzesień), 25.11.2026 (za październik), 28.12.2026 (za listopad, bo 25.12
# to święto, a 26.12 i 27.12 to sobota i niedziela), 27.04.2026 (za marzec, bo 25.04 to sobota, 26.04 niedziela),
# 27.07.2026 (za czerwiec, bo 25.07 to sobota, 26.07 niedziela).
@pytest.mark.parametrize(
    ("rodzaj", "okres", "kwartalny", "dowod", "oczekiwane"),
    [
        # (okres, zerowa, korekta)
        ("WDT", "2026-09", False, date(2026, 10, 20), (("2026-09", True, False),)),
        ("WDT", "2026-09", False, date(2026, 11, 20), (("2026-09", True, True),)),
        ("WDT", "2026-09", False, None, (("2026-11", False, False),)),
        # Dowód po terminie za okres +2: 0 % wraca do września, a listopad nie wykazuje dostawy (korekta).
        ("WDT", "2026-09", False, date(2027, 1, 12), (("2026-09", True, True),)),
        ("EKS", "2026-09", False, date(2026, 11, 20), (("2026-10", True, False),)),
        ("EKS", "2026-09", False, None, (("2026-10", False, False),)),
        # Kwartalny WDT wykazuje się w miesiącu powstania obowiązku (objaśnienia do JPK, cz. II pkt 13),
        # a termin dowodu zostaje kwartalny. Bez dowodu w terminie idzie do następnego kwartału.
        ("WDT", "2026-01", True, date(2026, 4, 10), (("2026-01", True, False),)),
        ("WDT", "2026-01", True, None, (("2026-06", False, False),)),
        ("WDT", "2026-01", True, date(2026, 7, 10), (("2026-01", True, True),)),
        # Kwartalny eksport też wykazuje się w miesiącu powstania obowiązku (objaśnienia cz. II pkt 13).
        ("EKS", "2026-07", True, date(2026, 8, 10), (("2026-07", True, False),)),
        ("EKS", "2026-07", True, date(2026, 9, 10), (("2026-07", True, False),)),
    ],
)
def test_wykazania_wedlug_art_42_ust_12_i_12a_oraz_41_ust_7(rodzaj, okres, kwartalny, dowod, oczekiwane):
    wynik = nabycie.wykazania(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
    assert tuple((w.okres, w.zerowa, w.korekta) for w in wynik) == oczekiwane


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
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
        kurs=kurs,
        tabela_nbp="173/A/NBP/2026" if kurs is not None else None,
    )


def test_druga_stawka_bez_daty_bierze_date_zapisana_na_dokumencie(cfg_i_baza):
    # Jedna faktura, dwie stawki: data zapłaty z pierwszej stawki idzie na drugą, która jej nie podaje.
    _cfg, conn = cfg_i_baza
    _wnt(conn, data_zaplaty=date(2026, 9, 20))
    _wnt(conn, stawka="8", kwota="500")

    assert [tuple(w) for w in conn.execute("SELECT stawka_vat, data_zaplaty FROM rejestr_vat_nabycie_towarow ORDER BY id").fetchall()] == [
        ("23", "2026-09-20"),
        ("8", "2026-09-20"),
    ]


def test_druga_stawka_z_inna_data_zaplaty_odmawia_bez_zapisu(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _wnt(conn, data_zaplaty=date(2026, 9, 20))

    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn, stawka="8", kwota="500", data_zaplaty=date(2026, 9, 21))

    assert blad.value.kod == "rejestr_vat.nabycie_dokument"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


def test_zmiana_prawa_zapisuje_date_na_wszystkich_stawkach_dokumentu(cfg_i_baza):
    # Dwie stawki jednej faktury bez daty: data podana przy zmianie prawa trafia na obie pierwotne pozycje,
    # a dziennik zmiany ma stan przed (brak) i po (data).
    _cfg, conn = cfg_i_baza
    pierwsza = _wnt(conn)
    _wnt(conn, stawka="8", kwota="500")

    nabycie.ustaw_odliczenie(
        conn, nabycie_id=pierwsza.id, prawo_do_odliczenia="pelne", proporcja=None, data_zaplaty=date(2026, 9, 20)
    )

    assert [tuple(w) for w in conn.execute("SELECT data_zaplaty FROM rejestr_vat_nabycie_towarow ORDER BY id").fetchall()] == [
        ("2026-09-20",),
        ("2026-09-20",),
    ]
    assert [tuple(w) for w in conn.execute(
        "SELECT json_extract(dane_przed, '$.data_zaplaty'), json_extract(dane_po, '$.data_zaplaty') "
        "FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_odliczenie'"
    ).fetchall()] == [(None, "2026-09-20")]


def test_wnt_zapisany_drugi_raz_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn)
    assert blad.value.kod == "rejestr_vat.nabycie_duplikat"


def _wnt_pln(conn, *, odliczenie: str | None, proporcja: Decimal | None = None, srodek_trwaly: bool = False):
    """WNT w PLN z 10.09.2026: 100 000 zł netto, VAT 23 % = 23 000 zł (bez kursu, bo PLN)."""
    return nabycie.zapisz_wnt(
        conn,
        dowod="DE-SAMOCHOD/2026/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="PLN",
        kwota=Decimal("100000"),
        stawka_vat="23",
        prawo_do_odliczenia=odliczenie,
        proporcja=proporcja,
        srodek_trwaly=srodek_trwaly,
    )


def test_korekta_roczna_wnt_pojazd_50_70_na_100_daje_plus_3450(cfg_i_baza, monkeypatch):
    # WNT 100 000 zł, VAT 23 000 zł, pojazd-50 z proporcją wstępną 70 %: odliczone 0,5 × 0,7 × 23 000 = 8 050 zł.
    # Proporcja roku 100 %: odliczone 0,5 × 23 000 = 11 500 zł. Korekta roczna art. 91 ust. 1: +3 450 zł.
    _cfg, conn = cfg_i_baza
    monkeypatch.setattr(korekty_vat, "_obroty_roku", lambda _conn, _rok: (Decimal("100000"), Decimal("100000")))
    wynik = nabycie.zapisz_wnt(
        conn,
        dowod="DE-SAMOCHOD/2026/2",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="PLN",
        kwota=Decimal("100000"),
        stawka_vat="23",
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.35"),
        srodek_trwaly=False,
        udzial_pojazdu=Decimal("0.5"),
    )
    assert korekty_vat.korekty_roczne(conn, 2026).nabycie == {wynik.id: Decimal("3450")}

    # Wycofany wpis nie jest w JPK, więc nie ma też korekty rocznej.
    nabycie.wycofaj_nabycie(conn, nabycie_id=wynik.id, uzasadnienie="pomyłka w fakturze")
    assert korekty_vat.korekty_roczne(conn, 2026).nabycie == {}


def test_wnt_pojazd_50_proc_srodek_daje_k41_polowe_vat(cfg_i_baza):
    # Samochód (środek trwały) z WNT do użytku mieszanego: 100 000 zł x 23 % = 23 000 zł VAT (K_24).
    # Połowa z art. 86a ust. 1 ustawy o VAT to 23 000 zł x 0,5 = 11 500 zł do odliczenia (K_41). Netto do K_40
    # w pełnej kwocie. K_42 i K_43 puste: nabycie środka trwałego nie wchodzi do K_42/K_43.
    _cfg, conn = cfg_i_baza
    _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)
    dane = jpk_dane.zbierz(conn, _OKRES)
    assert dane.k_24 == Decimal("23000.00")
    assert dane.k_40 == Decimal("100000.00")
    assert dane.k_41 == Decimal("11500.00")
    assert (dane.k_42, dane.k_43) == (Decimal("0"), Decimal("0"))
    assert dane.podatek_naliczony == Decimal("11500.00")


def test_wnt_srodek_z_czesciowym_prawem_idzie_do_wyjasnien_bez_kwoty_k44(cfg_i_baza):
    # WNT 100 000 zł netto, VAT 23 000 zł, środek trwały z proporcją 50 %. Wpis nabycia nie niesie roku oddania, więc
    # korekty z proporcji (art. 91 ust. 2) program nie liczy i nie zgaduje kwoty. Pozycja idzie do wyjaśnień w 01.2027
    # z VAT 23 000 zł, a K_45 nabycia środka nie bierze (`srodek_trwaly = 0`), więc nie ma podwójnego liczenia.
    _cfg, conn = cfg_i_baza
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)

    assert korekty_vat.korekty_roczne(conn, 2026).nabycie == {}
    assert korekty_vat.wiersze_okresu(conn, "2027-01")[1] == ()
    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2027-01")
    assert [(p.rodzaj, p.strona, p.faktura_id, p.kwota) for p in pozycje] == [
        ("srodek_nabycia", "nabycie", wynik.id, Decimal("23000"))
    ]
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-02") == ()


def test_wnt_srodek_z_danymi_daje_k44_z_proporcji_i_nie_wchodzi_do_k45(cfg_i_baza):
    # WNT 100 000 zł netto, VAT 23 000 zł, środek trwały, proporcja zakupu 0,5 (odliczone 11 500 zł).
    # Rok oddania 2026, rodzaj: nie nieruchomość, więc okres 5 lat (art. 91 ust. 2).
    # Proporcja roku 2026 z obrotu: 80 000 z prawem z 100 000 zł, czyli 0,8 (odliczenie 18 400 zł, nieodliczone 4 600 zł).
    # Różnica za 2026: 11 500 - 4 600 = 6 900 zł więcej odliczenia. Pierwszy rok okresu to 2026, więc 1/5 = 1 380,00 zł.
    # Ten sam zakup nie wchodzi do K_45: K_45 bierze nabycie tylko bez środka trwałego, więc jego lista jest pusta.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 11, data="2026-06-15", kod="PL", pozycje=(("23", "80000.00"), ("zw", "20000.00")))
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)
    korekty_vat.zapisz_dane_srodka_nabycia(
        conn, nabycie_id=wynik.id, rok_oddania=2026, miesiac_oddania=None, nieruchomosc=False, kontekst=kontekst_testowy()
    )

    assert korekty_vat.korekty_roczne(conn, 2026).nabycie == {}
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-01") == ()
    zakup = korekty_vat.wiersze_okresu(conn, "2027-01")[1]
    assert [w.kwoty for w in zakup] == [{"k_44": Decimal("1380.00")}]
    assert korekty_vat.wiersze_okresu(conn, "2027-02")[1] == ()


def test_wnt_srodek_z_pelnym_prawem_art90_daje_k44_z_proporcji_100_na_80(cfg_i_baza):
    # WNT 100 000 zł netto, VAT 23 000 zł, środek trwały z prawem pełnym i źródłem art. 90 (proporcja wstępna 100 %, czyli
    # odliczone 23 000 zł). Rok oddania 2026, nie nieruchomość, więc okres 5 lat (art. 91 ust. 2).
    # Proporcja roku 2026: 80 000 zł z prawem z 100 000 zł obrotu, czyli 0,8 (odliczenie 18 400 zł).
    # Różnica za 2026: 23 000 × (0,8 − 1,0) = −4 600 zł, czyli mniej odliczenia. Pierwszy rok okresu to 2026, więc 1/5 = −920,00 zł.
    # Przed poprawką nabycie z `pelne` nie niosło źródła, więc K_44 wynosiło zero i pozycja nie wchodziła do korekty.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 11, data="2026-06-15", kod="PL", pozycje=(("23", "80000.00"), ("zw", "20000.00")))
    wynik = nabycie.zapisz_wnt(
        conn,
        dowod="DE-SRODEK/2026/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="PLN",
        kwota=Decimal("100000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=True,
        podstawa_proporcji="art90",
    )
    korekty_vat.zapisz_dane_srodka_nabycia(
        conn, nabycie_id=wynik.id, rok_oddania=2026, miesiac_oddania=None, nieruchomosc=False, kontekst=kontekst_testowy()
    )

    assert korekty_vat.korekty_roczne(conn, 2026).nabycie == {}
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-01") == ()
    zakup = korekty_vat.wiersze_okresu(conn, "2027-01")[1]
    assert [w.kwoty for w in zakup] == [{"k_44": Decimal("-920.00")}]


def test_import_proporcja_art90_100_zapisuje_zrodlo_przez_usluge(cfg_i_baza):
    # Import (`uslugi.towary_ue.zapisz_import`) z wyborem `proporcja-art90` i szacunkiem 100 %: prawo pełne z źródłem
    # `szacunek_ust8`, tak jak przy WNT. Gdyby usługa gubiła źródło, korekta roczna importu by go nie zobaczyła.
    _cfg, conn = cfg_i_baza
    wynik = uslugi_towary_ue.zapisz_import(
        conn,
        kontekst=kontekst_testowy(),
        dowod="23PL-SZAC/2026/1",
        nazwa_dostawcy="Shenzhen Parts Ltd",
        data_dopuszczenia="2026-09-05",
        kwota="7400",
        stawka_vat="23",
        odliczenie="proporcja-art90",
        proporcja_szacunkowa="1",
    )

    assert conn.execute(
        "SELECT prawo_do_odliczenia, podstawa_proporcji FROM rejestr_vat_nabycie_towarow WHERE id = ?", (wynik.id,)
    ).fetchone() == ("pelne", "szacunek_ust8")


def test_wnt_proporcja_art90_100_zapisuje_zrodlo_przez_usluge(cfg_i_baza):
    # Droga publiczna WNT (`uslugi.towary_ue.zapisz_wnt`) z wyborem `proporcja-art90` bez obrotów: szacunek 100 % (art. 90 ust. 8)
    # daje prawo pełne i źródło `szacunek_ust8`. Korekta roczna czyta źródło z wiersza, więc gubienie go w usłudze zostawiłoby
    # wiersz bez podstawy. Asercja idzie na wiersz rejestru, a nie na wartości podane wprost do warstwy rejestru.
    _cfg, conn = cfg_i_baza
    wynik = uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst_testowy(),
        dowod="DE-SZAC/2026/1",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2026-09-10",
        data_wystawienia="2026-09-10",
        waluta="PLN",
        kwota="100000",
        stawka_vat="23",
        odliczenie="proporcja-art90",
        proporcja_szacunkowa="1",
    )

    assert conn.execute(
        "SELECT prawo_do_odliczenia, podstawa_proporcji FROM rejestr_vat_nabycie_towarow WHERE id = ?", (wynik.id,)
    ).fetchone() == ("pelne", "szacunek_ust8")


def test_zmiana_prawa_z_art90_zapisuje_podstawe_w_dzienniku(cfg_i_baza):
    # WNT z pełnym prawem i źródłem art. 90, potem zmiana prawa bez proporcji. Zmiana kasuje `podstawa_proporcji`, więc
    # dziennik ma pokazać ją przed zmianą i po niej. Przed poprawką pole nie było w dzienniku wcale.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 11, data="2026-06-15", kod="PL", pozycje=(("23", "80000.00"), ("zw", "20000.00")))
    wynik = nabycie.zapisz_wnt(
        conn,
        dowod="DE-SRODEK/2026/2",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="PLN",
        kwota=Decimal("100000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        proporcja=None,
        srodek_trwaly=True,
        podstawa_proporcji="art90",
    )

    nabycie.ustaw_odliczenie(conn, nabycie_id=wynik.id, prawo_do_odliczenia="pelne", proporcja=None)

    przed, po = _dziennik_nabycia(conn, "rejestr_vat_nabycie_odliczenie")[-1]
    assert przed["podstawa_proporcji"] == "art90"
    assert po["podstawa_proporcji"] is None


def test_nota_z_2028_nie_zmienia_k44_za_2026_ani_progu_tego_roku(cfg_i_baza):
    # WNT 100 000 zł netto, VAT 23 000 zł, proporcja 0,5 (odliczone 11 500 zł), środek trwały, rok oddania 2026. K_44 za 2026
    # w 01.2027 to 1/5 z różnicy 6 900 zł = 1 380,00 zł, jak w teście wyżej.
    # Nota z 05.03.2028 zdejmuje 90 000 zł netto i 20 700 zł VAT. Po niej środek to 10 000 zł netto i 2 300 zł VAT, czyli
    # wartość 10 000 + 2 300 × 0,5 = 11 150 zł, poniżej 15 000 zł. Za 2026 nota nic nie zmienia: wartość to dalej
    # 100 000 + 11 500 = 111 500 zł, rozłożenie zostaje i K_44 w 01.2027 to 1 380,00 zł. Gdyby nota liczyła się wstecz,
    # próg zdjąłby rozłożenie i cała różnica 6 900 zł wpadłaby w 01.2027.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 11, data="2026-06-15", kod="PL", pozycje=(("23", "80000.00"), ("zw", "20000.00")))
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)
    korekty_vat.zapisz_dane_srodka_nabycia(
        conn, nabycie_id=wynik.id, rok_oddania=2026, miesiac_oddania=None, nieruchomosc=False, kontekst=kontekst_testowy()
    )
    nabycie.zapisz_korekte(
        conn,
        nabycie_id=wynik.id,
        dowod="DE-KOR/2028/1",
        data_wystawienia=date(2028, 3, 5),
        kwota=Decimal("90000"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2028, 3, 5),
        dzisiaj=date(2028, 3, 5),
    )

    za_2026 = korekty_vat._nabycie_srodka(conn, wynik.id, do_okresu="2026-12")
    po_nocie = korekty_vat._nabycie_srodka(conn, wynik.id)
    assert (Decimal(za_2026["netto_pln"]), Decimal(za_2026["podatek_pln"])) == (Decimal("100000.00"), Decimal("23000.00"))
    assert (Decimal(po_nocie["netto_pln"]), Decimal(po_nocie["podatek_pln"])) == (Decimal("10000.00"), Decimal("2300.00"))
    zakup = korekty_vat.wiersze_okresu(conn, "2027-01")[1]
    assert [w.kwoty for w in zakup] == [{"k_44": Decimal("1380.00")}]


def test_wnt_bez_k44_pelna_nota_zwracajaca_vat_nie_zostawia_pozycji_zero(cfg_i_baza):
    # WNT 100 000 zł netto, VAT 23 000 zł, środek trwały z proporcją 50 %, udział pojazdu nieznany, więc K_44 program nie liczy.
    # Bez noty pozycja `srodek_nabycia` w 01.2027 z VAT 23 000 zł. Nota z 10.02.2027 cofa nabycie od początku (przyczyna
    # od wystawienia, więc okres nabycia): 100 000 zł netto i 23 000 zł VAT. VAT za 2026 po korekcie to 0 zł i pozycja
    # znika zamiast zostać z kwotą 23 000 zł.
    _cfg, conn = cfg_i_baza
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET udzial_pojazdu = 'nieznany' WHERE id = ?", (wynik.id,))
    conn.commit()
    pozycje = korekty_vat.wyjasnienia_okresu(conn, "2027-01")
    assert [(p.rodzaj, p.strona, p.faktura_id, p.kwota) for p in pozycje] == [
        ("srodek_nabycia", "nabycie", wynik.id, Decimal("23000"))
    ]

    nabycie.zapisz_korekte(
        conn,
        nabycie_id=wynik.id,
        dowod="DE-KOR/2027/1",
        data_wystawienia=date(2027, 2, 10),
        kwota=Decimal("100000"),
        przyczyna_od_wystawienia=True,
        dzisiaj=date(2027, 2, 10),
    )
    assert korekty_vat.wyjasnienia_okresu(conn, "2027-01") == ()


def test_wnt_srodek_bez_roku_oddania_to_odmowa_bez_zapisu(cfg_i_baza):
    # Nabycie nie ma ewidencji środka, więc rok oddania wpisuje człowiek. Bez roku program nie zgaduje: odmowa.
    _cfg, conn = cfg_i_baza
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.zapisz_dane_srodka_nabycia(
            conn, nabycie_id=wynik.id, rok_oddania=None, miesiac_oddania=None, nieruchomosc=False,
            kontekst=kontekst_testowy(),
        )

    assert blad.value.kod == "korekty.brak_roku_oddania"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_nabycia").fetchone()[0] == 0


def test_wnt_pelne_odliczenie_daje_pelny_vat_w_k43(cfg_i_baza):
    # Pełne prawo: K_43 = VAT 23 000 zł.
    _cfg, conn = cfg_i_baza
    _wnt_pln(conn, odliczenie="pelne")
    dane = jpk_dane.zbierz(conn, _OKRES)
    assert dane.k_43 == Decimal("23000.00")


def test_wnt_bez_prawa_do_odliczenia_nie_wchodzi_do_k42_k43(cfg_i_baza):
    # Art. 88: bez prawa nie ma wiersza zakupu w JPK, ale podatek należny z WNT (K_24) zostaje.
    cfg, conn = cfg_i_baza
    _wnt_pln(conn, odliczenie="brak")
    dane = jpk_dane.zbierz(conn, _OKRES)
    assert dane.k_24 == Decimal("23000.00")
    assert dane.podatek_nalezny == Decimal("23000.00")
    assert (dane.k_42, dane.k_43) == (Decimal("0"), Decimal("0"))
    assert len(dane.zakup) == 0
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    xml = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO).xml_bytes
    assert WalidatorXSD(_XSD / "JPK_V7M(3)_schemat.xsd").waliduj(xml).ok is True


@pytest.mark.parametrize(
    ("prawo", "proporcja"),
    [
        (None, None),
        ("nieznane", None),
        ("czesciowe", None),
        ("czesciowe", Decimal("1")),
        ("pelne", Decimal("0.5")),
    ],
)
def test_zapis_nabycia_bez_jednoznacznego_prawa_odmawia(cfg_i_baza, prawo, proporcja):
    _cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt_pln(conn, odliczenie=prawo, proporcja=proporcja)
    assert blad.value.kod == "rejestr_vat.nabycie_odliczenie"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def test_usluga_wnt_pojazd_50_mnozy_polowe_przez_proporcje(cfg_i_baza):
    # Obrót 2025: 70 000 zł z prawem i 30 000 zł zwolnione, proporcja 70 %. Pojazd 50 %: 23 000 zł VAT × 0,5 × 0,7 = 8 050 zł.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 10, data="2025-06-15", kod="PL", pozycje=(("23", "70000.00"), ("zw", "30000.00")))
    wynik = uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst_testowy(),
        dowod="DE-SAMOCHOD/2026/2",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2026-09-10",
        data_wystawienia="2026-09-10",
        waluta="PLN",
        kwota="100000",
        stawka_vat="23",
        srodek_trwaly="nie",
        odliczenie="pojazd-50",
    )
    assert wynik.vat_do_odliczenia_pln == Decimal("8050.00")
    assert wynik.opis_odliczenia == "do odliczenia 8050.00 zł (K_43)"
    wiersz = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_nabycie_towarow"
    ).fetchone()
    assert wiersz[0] == "czesciowe"
    assert Decimal(wiersz[1]) == Decimal("0.35")


def test_pojazd_50_przy_proporcji_80_proc_daje_92_zl(cfg_i_baza):
    # Ręcznie: obrót 2025 z prawem 80 000 zł z 100 000 zł, proporcja 80 %. WNT 1000 zł × 23 % = 230,00 zł VAT.
    # Pojazd 50 %: 230,00 × 0,5 × 0,8 = 92,00 zł do odliczenia. Samo 50 % dawałoby 115,00 zł.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 10, data="2025-06-15", kod="PL", pozycje=(("23", "80000.00"), ("zw", "20000.00")))
    wynik = uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst_testowy(),
        dowod="DE-SAMOCHOD/2026/4",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2026-09-10",
        data_wystawienia="2026-09-10",
        waluta="PLN",
        kwota="1000",
        stawka_vat="23",
        srodek_trwaly="nie",
        odliczenie="pojazd-50",
    )
    assert wynik.vat_do_odliczenia_pln == Decimal("92.00")
    assert wynik.opis_odliczenia == "do odliczenia 92.00 zł (K_43)"


def test_usluga_proporcja_art90_bez_obrotu_roku_poprzedniego_odmawia(cfg_i_baza):
    # Bez obrotu w roku 2025 program nie ma proporcji z art. 90 (ust. 8 daje ją podatnik), więc nie zgaduje.
    _cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.zapisz_wnt(
            conn,
            kontekst=kontekst_testowy(),
            dowod="DE-SAMOCHOD/2026/3",
            nazwa_dostawcy="Muster GmbH",
            kraj_dostawcy="DE",
            nr_vat_dostawcy="DE123456789",
            data_dostawy="2026-09-10",
            data_wystawienia="2026-09-10",
            waluta="PLN",
            kwota="100000",
            stawka_vat="23",
            srodek_trwaly="nie",
            odliczenie="proporcja-art90",
        )
    assert blad.value.kod == "rejestr_vat.nabycie_proporcja"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def test_usluga_proporcja_art90_z_obrotu_roku_poprzedniego_daje_udzial(cfg_i_baza):
    # Obrót 2025: 70 000 zł z prawem (stawka 23 %) i 30 000 zł zwolnione (zw), razem 100 000 zł.
    # Proporcja = 70 000 / 100 000 = 70 % (zaokrąglenie w górę, art. 90 ust. 3 i 4).
    # VAT z WNT 23 000 zł x 0,70 = 16 100 zł do K_43.
    _cfg, conn = cfg_i_baza
    _faktura(conn, 10, data="2025-06-15", kod="PL", pozycje=(("23", "70000.00"), ("zw", "30000.00")))
    wynik = uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst_testowy(),
        dowod="DE-SAMOCHOD/2026/4",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2026-09-10",
        data_wystawienia="2026-09-10",
        waluta="PLN",
        kwota="100000",
        stawka_vat="23",
        srodek_trwaly="nie",
        odliczenie="proporcja-art90",
    )
    assert wynik.vat_do_odliczenia_pln == Decimal("16100.00")
    assert jpk_dane.zbierz(conn, _OKRES).k_43 == Decimal("16100.00")


def test_wiersz_sprzed_wyboru_prawa_odmawia_jpk_tylko_za_swoj_okres(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _wnt(conn)
    # Wiersz zapisany przed migracją 0206 nie ma prawa do odliczenia.
    conn.execute(
        "UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = NULL, vat_do_odliczenia_pln = NULL"
    )
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, _OKRES)
    assert blad.value.kod == "rejestr_vat.nabycie_bez_odliczenia"
    # Komunikat podaje polecenie, którym człowiek uzupełni brak (id wiersza).
    assert "rejestr-vat nabycie-odliczenie --id 1" in str(blad.value)
    # Okres bez tego nabycia nie jest odmawiany.
    assert jpk_dane.zbierz(conn, "2026-10").k_42 == Decimal("0")
    # Po uzupełnieniu JPK za okres powstaje z pełnym odliczeniem.
    uslugi_towary_ue.ustaw_odliczenie(
        conn, kontekst=kontekst_testowy(), nabycie_id=1, odliczenie="pelne", srodek_trwaly="nie"
    )
    dane = jpk_dane.zbierz(conn, _OKRES)
    assert dane.k_43 == Decimal("989.00")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    assert v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO).xml_bytes


def _korekta_pary(conn, nr: int, *, data: str, korygowana: int, zmiany, typ: int = 1) -> int:
    """Korekta z parami przed i po, jak zapisuje `faktury/korekta.py`: każda zmieniona pozycja daje wiersz przed (kopia
    pozycji korygowanej, `stan_przed` = 1) i wiersz po (nowa stawka i netto). `zmiany` to ((id pozycji korygowanej,
    stawka, netto), ...). Seria FK i TypKorekty ustawiane przy zapisie, tak jak w produkcji, zanim rejestr zasili korektę."""
    numer = f"FK/2026/{nr}"
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, tryb_wystawienia, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik,
            seria, koryguje_fakture_id, typ_korekty
        ) VALUES (?, 2026, ?, ?, ?, '1122003017', '123456789', 'Kontrahent', 'ul. Testowa 1',
                  'vat', '0', '0', '0', 'przyjeta', 'online', ?, 'DE', 'vat_ue', 0, 'FK', ?, ?)
        """,
        (numer, nr, data, data, f"1122003017-{data.replace('-', '')}-ABCDEF-123456-{nr:02X}", korygowana, typ),
    )
    faktura_id = cur.lastrowid
    lp = 0
    for poz_id, stawka, netto in zmiany:
        przed = conn.execute(
            "SELECT nazwa, ilosc, jm, cena_netto, wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto "
            "FROM pozycja_faktury_sprzedazy WHERE id = ?",
            (poz_id,),
        ).fetchone()
        nazwa, ilosc, jm, cena_przed, netto_przed, stawka_przed, vat_przed, brutto_przed = przed
        for wiersz in (
            (nazwa, ilosc, jm, cena_przed, netto_przed, stawka_przed, vat_przed, brutto_przed, 1),
            (nazwa, ilosc, jm, netto, netto, stawka, str(_vat_pozycji(stawka, Decimal(netto))),
             str(Decimal(netto) + _vat_pozycji(stawka, Decimal(netto))), 0),
        ):
            lp += 1
            conn.execute(
                """
                INSERT INTO pozycja_faktury_sprzedazy (
                    faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                    stawka_vat, kwota_vat, wartosc_brutto, stan_przed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (faktura_id, lp, *wiersz),
            )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    return faktura_id


def _pierwsza_pozycja(conn, faktura: int) -> int:
    return _pozycje_id(conn, faktura)[0]


def test_korekta_wprowadzajaca_wdt_z_dowodem_wchodzi_raz_w_okresie_korzenia(cfg_i_baza):
    # Pierwotna krajowa 1000,00 zł (23 %) z września. Korekta TypKorekty 1 zmienia ją na WDT 1000,00 zł (0 WDT).
    # Dowód z 10.10.2026 przychodzi przed terminem JPK za wrzesień (26.10.2026), więc WDT wchodzi 0 % w okresie
    # korzenia, dokładnie raz: K_21 = 1000 zł w wierszu korekty FK/2026/2. Zwykła część korekty -1000 zł i -230 zł
    # VAT zdejmuje wrześniową sprzedaż krajową z korzenia, więc K_19 i K_20 wężyły do zera.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="PL", pozycje=(("23", "1000.00"),))
    korekta = _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen, zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "1000.00"),)
    )
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=korekta, rodzaj="WDT", data_otrzymania=date(2026, 10, 10),
        dokument="CMR 1/2026", dzisiaj=date(2026, 10, 12),
    )

    wrzesien = jpk_dane.zbierz(conn, "2026-09")
    wiersze_wdt = [w for w in wrzesien.sprzedaz if w.kwoty.get("k_21")]
    assert [w.dowod_sprzedazy for w in wiersze_wdt] == ["FK/2026/2"]
    assert wrzesien.k_21 == Decimal("1000.00")
    assert wrzesien.k_19 == Decimal("0")
    assert wrzesien.k_20 == Decimal("0")
    # Suma ewidencji zgadza się z polem deklaracji: K_21 to suma wierszy.
    assert sum((w.kwoty.get("k_21", Decimal(0)) for w in wrzesien.sprzedaz), Decimal(0)) == wrzesien.k_21


def test_korekta_wprowadzajaca_wdt_bez_dowodu_wchodzi_raz_ze_stawka_krajowa_za_listopad(cfg_i_baza):
    # To samo, bez dowodu. Dowód WDT nie ma, więc dostawa idzie ze stawką krajową w okresie z art. 42 ust. 12 pkt 2
    # (dla miesięcznego WDT: wrzesień + 2 = listopad). Stawka 23 % jest cechą towaru z pozycji korzenia, więc
    # K_19 = 1000 zł, K_20 = 230 zł, a wrześniowe K_21 = 0. Wiersz korekty wchodzi do JPK raz, za listopad.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="PL", pozycje=(("23", "1000.00"),))
    korekta = _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen, zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "1000.00"),)
    )

    wrzesien = jpk_dane.zbierz(conn, "2026-09")
    assert wrzesien.k_21 == Decimal("0")
    assert wrzesien.k_19 == Decimal("0")
    listopad = jpk_dane.zbierz(conn, "2026-11")
    wiersze_korekty = [w for w in listopad.sprzedaz if w.dowod_sprzedazy == "FK/2026/2"]
    assert len(wiersze_korekty) == 1
    assert wiersze_korekty[0].kwoty == {"k_19": Decimal("1000.00"), "k_20": Decimal("230.00")}
    assert listopad.k_19 == Decimal("1000.00")
    assert listopad.k_20 == Decimal("230.00")

    # Brak dowodu zgłasza się raz na łańcuch, na fakturze, która niesie stawkę 0 % (korekcie).
    brak = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "brak_dowodu"]
    assert [p.faktura_sprzedazy_id for p in brak] == [korekta]


def test_dwie_stawki_krajowe_korekta_8_proc_zdejmuje_vat_z_wlasciwej_stawki(cfg_i_baza):
    # WDT 1000,00 zł bez dowodu: pozycja A 600,00 zł (stawka krajowa 23 %), pozycja B 400,00 zł (stawka krajowa 8 %).
    # Wrzesień wypada w listopadzie (WDT bez dowodu: wrzesień + 2). Korekta TypKorekty 1 zdejmuje -400,00 zł z pozycji B.
    # Ręcznie: korekta K_21 = -400 zł idzie w całości na grupę 8 %: K_17 = -400 zł, K_18 = -400 x 8 % = -32 zł.
    # Korzeń: K_19 = 600 zł, K_20 = 600 x 23 % = 138 zł, K_17 = 400 zł, K_18 = 32 zł.
    # Listopad: K_19 = 600 zł, K_20 = 138 zł, K_17 = 400 - 400 = 0 zł, K_18 = 32 - 32 = 0 zł.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(
        conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE",
        pozycje=(("0 WDT", "600.00"), ("0 WDT", "400.00")),
    )
    pozycja_a, pozycja_b = _pozycje_id(conn, korzen)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawki_pozycji={pozycja_a: "23", pozycja_b: "8"}, cena="netto")
    korekta = _korekta_pary(conn, 2, data="2026-09-20", korygowana=korzen, zmiany=((pozycja_b, "0 WDT", "0.00"),))

    listopad = jpk_dane.zbierz(conn, "2026-11")
    assert listopad.k_19 == Decimal("600.00")
    assert listopad.k_20 == Decimal("138.00")
    assert listopad.k_17 == Decimal("0")
    assert listopad.k_18 == Decimal("0")
    wiersz_korekty = [w for w in listopad.sprzedaz if w.dowod_sprzedazy == "FK/2026/2"]
    assert wiersz_korekty[0].kwoty == {"k_17": Decimal("-400.00"), "k_18": Decimal("-32.00")}
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("0")


def test_korekta_korekty_trzy_wiersze_suma_rowna_ostatecznej_wartosci(cfg_i_baza):
    # WDT 1000,00 zł bez dowodu (stawka krajowa 23 %). Korekta 1: 600,00 zł (-400). Korekta 2 do korekty 1: 500,00 zł
    # (-100). Ostateczna wartość 500,00 zł. Każde ogniwo daje swój wiersz: 1000 (korzeń), -400 (FK/2026/2),
    # -100 (FK/2026/3). Suma netto 500 zł, VAT 500 x 23 % = 115 zł, w listopadzie (bez dowodu).
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawka_vat="23", cena="netto")
    korekta1 = _korekta_pary(conn, 2, data="2026-09-20", korygowana=korzen, zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "600.00"),))
    _korekta_pary(
        conn, 3, data="2026-09-25", korygowana=korekta1,
        zmiany=((_pozycje_id(conn, korekta1)[1], "0 WDT", "500.00"),),
    )

    listopad = jpk_dane.zbierz(conn, "2026-11")
    wiersze = [w for w in listopad.sprzedaz if "k_19" in w.kwoty]
    assert sorted(w.dowod_sprzedazy for w in wiersze) == ["FK/2026/2", "FK/2026/3", "FV/2026/1"]
    assert listopad.k_19 == Decimal("500.00")
    assert listopad.k_20 == Decimal("115.00")


def test_korekta_typu_2_bez_dowodu_zwieksza_stawke_krajowa_w_pozniejszym_okresie(cfg_i_baza):
    # WDT 1000,00 zł z września bez dowodu, stawka krajowa 23 %. Korekta TypKorekty 2 wystawiona 05.10.2026 zwiększa
    # pozycję do 1200,00 zł. Zwiększenie jest częścią tej samej dostawy: bez dowodu ma stawkę krajową (nie 0 %),
    # w późniejszym z okresów: miesiąc korekty (październik) i okres korzenia + 2 (listopad). Listopad: K_19 = 1000 + 200 = 1200 zł,
    # K_20 = 1200 x 23 % = 276 zł. Październik i wrzesień bez K_19 i K_21.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawka_vat="23", cena="netto")
    _korekta_pary(
        conn, 2, data="2026-10-05", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "1200.00"),), typ=2,
    )

    assert jpk_dane.zbierz(conn, "2026-10").k_19 == Decimal("0")
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("0")
    listopad = jpk_dane.zbierz(conn, "2026-11")
    assert listopad.k_19 == Decimal("1200.00")
    assert listopad.k_20 == Decimal("276.00")
    assert sorted(w.dowod_sprzedazy for w in listopad.sprzedaz if "k_19" in w.kwoty) == ["FK/2026/2", "FV/2026/1"]


def _dowod(conn, faktura: int, rodzaj: str, dzien: date) -> None:
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj=rodzaj, data_otrzymania=dzien, dokument="DOW/1/2026", dzisiaj=dzien,
    )


def test_obnizka_eksportu_z_dowodem_po_terminie_korekty_ma_zero_procent(cfg_i_baza):
    # Eksport 15.09.2026 na 10 000,00 zł, zwrot 20.09.2026 na 4 000,00 zł (TypKorekty 2), dowód 10.11.2026: po terminie za
    # wrzesień (26.10), przed terminem za październik (25.11). Dostawa wychodzi w październiku z 0 %, więc korekta też:
    # K_22 = 10 000 - 4 000 = 6 000,00 zł, K_19 i K_20 = 0. We wrześniu nie ma nic.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", kod="US", pozycje=(("0 EX", "10000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawka_vat="23", cena="netto")
    _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 EX", "6000.00"),), typ=2,
    )
    _dowod(conn, korzen, "EKS", date(2026, 11, 10))

    pazdziernik = jpk_dane.zbierz(conn, "2026-10")
    assert (pazdziernik.k_22, pazdziernik.k_19, pazdziernik.k_20) == (Decimal("6000.00"), Decimal("0"), Decimal("0"))
    assert jpk_dane.zbierz(conn, "2026-09").k_22 == Decimal("0")


def test_obnizka_wdt_z_dowodem_po_terminie_ma_zero_procent_w_jpk_i_vat_ue(cfg_i_baza):
    # WDT 15.09.2026 na 1 000,00 zł, rabat 05.10.2026 na 400,00 zł (TypKorekty 2), dowód 30.11.2026. Dostawa wraca do
    # września z 0 % (art. 42 ust. 12a), korekta wchodzi w październiku: K_21 = 1 000,00 i -400,00 zł. Listopad bez stawki
    # krajowej. VAT-UE za wrzesień 1 000 - 400 = 600 zł. Skrzynka wskazuje też plik za październik.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawka_vat="23", cena="netto")
    korekta = _korekta_pary(
        conn, 2, data="2026-10-05", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "600.00"),), typ=2,
    )
    _dowod(conn, korzen, "WDT", date(2026, 11, 30))

    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2026-10").k_21 == Decimal("-400.00")
    assert jpk_dane.zbierz(conn, "2026-11").k_19 == Decimal("0")
    assert vat_dane.zbierz(conn, "2026-09").pozycje == {("WDT", "DE", "123456789", 1): 600}
    braki = nabycie.brakujace_wywozu(conn, date(2026, 12, 1))
    # Oba wpisy wskazują korektę, najnowszą fakturę łańcucha ze stawką 0 %: na niej wpisuje się dowód.
    assert [b.naprawa for b in braki if b.faktura_sprzedazy_id == korekta] == [
        "złóż korektę JPK za 2026-09; złóż VAT-UE za 2026-09, a jeśli była już złożona, korektę VAT-UEK za 2026-09",
        "złóż korektę JPK za 2026-10, jeśli plik już poszedł",
    ]


def test_obnizka_wdt_bez_dowodu_zmniejsza_stawke_krajowa(cfg_i_baza):
    # WDT 1 000,00 zł z września bez dowodu, rabat 400,00 zł z 20.09.2026 (TypKorekty 2). Listopad: K_19 = 600,00 zł,
    # K_20 = 600 x 23 % = 138,00 zł.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawka_vat="23", cena="netto")
    _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "600.00"),), typ=2,
    )
    listopad = jpk_dane.zbierz(conn, "2026-11")
    assert (listopad.k_19, listopad.k_20) == (Decimal("600.00"), Decimal("138.00"))


def test_korekta_o_sumie_zero_przenosi_vat_miedzy_stawkami_krajowymi(cfg_i_baza):
    # WDT bez dowodu: A 600,00 zł (23 %), B 400,00 zł (8 %). Korekta: A na 700,00, B na 300,00, suma zmian 0.
    # Listopad: K_19 = 700,00, K_20 = 161,00, K_17 = 300,00, K_18 = 24,00 zł.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", pozycje=(("0 WDT", "600.00"), ("0 WDT", "400.00")))
    a, b = _pozycje_id(conn, korzen)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=korzen, stawki_pozycji={a: "23", b: "8"}, cena="netto")
    _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen, zmiany=((a, "0 WDT", "700.00"), (b, "0 WDT", "300.00")), typ=2,
    )
    listopad = jpk_dane.zbierz(conn, "2026-11")
    assert (listopad.k_19, listopad.k_20) == (Decimal("700.00"), Decimal("161.00"))
    assert (listopad.k_17, listopad.k_18) == (Decimal("300.00"), Decimal("24.00"))


@pytest.mark.parametrize(("stawka_drugiej", "k_19", "k_20", "odmowa"), [("23", "900.00", "207.00", False), ("8", None, None, True)])
def test_korekta_jednej_z_identycznych_pozycji(cfg_i_baza, stawka_drugiej, k_19, k_20, odmowa):
    # Dwie takie same pozycje po 500,00 zł, korekta jednej na 400,00 zł, bez dowodu. Przy tej samej stawce 23 % nie ma
    # znaczenia, która to pozycja: K_19 = 900,00 zł, K_20 = 207,00 zł. Przy 23 % i 8 % nie wiadomo, więc program odmawia.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", pozycje=(("0 WDT", "500.00"), ("0 WDT", "500.00")))
    conn.execute("UPDATE pozycja_faktury_sprzedazy SET nazwa = 'Towar' WHERE faktura_id = ?", (korzen,))
    conn.commit()
    a, b = _pozycje_id(conn, korzen)
    nabycie.zapisz_stawke_krajowa(
        conn, faktura_sprzedazy_id=korzen, stawki_pozycji={a: "23", b: stawka_drugiej}, cena="netto"
    )
    _korekta_pary(conn, 2, data="2026-09-20", korygowana=korzen, zmiany=((a, "0 WDT", "400.00"),), typ=2)

    _wiersze, odmowy = nabycie.wywoz_do_okresu(conn, "2026-11")
    assert bool(odmowy) is odmowa
    if not odmowa:
        listopad = jpk_dane.zbierz(conn, "2026-11")
        assert (listopad.k_19, listopad.k_20) == (Decimal(k_19), Decimal(k_20))


def test_wycofanie_jednego_z_dwoch_dowodow_mowi_o_drugim(cfg_i_baza):
    # Dowód jest i na fakturze, i na jej korekcie. Po wycofaniu pierwszego dostawa dalej ma 0 % (K_21 za wrzesień 600 zł),
    # więc komunikat wskazuje fakturę z drugim dowodem i nie mówi o stawce krajowej.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", pozycje=(("0 WDT", "1000.00"),))
    korekta = _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "600.00"),), typ=2,
    )
    _dowod(conn, korzen, "WDT", date(2026, 10, 10))
    _dowod(conn, korekta, "WDT", date(2026, 10, 12))

    tekst = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=korzen, uzasadnienie="Dokument innej wysyłki"
    )
    assert f"id={korekta}" in tekst
    assert "stawką krajową" not in tekst
    assert jpk_dane.zbierz(conn, "2026-09").k_21 == Decimal("600.00")


def test_drugi_dowod_w_tym_samym_okresie_nie_zmienia_zlozonego_pliku(cfg_i_baza):
    # Dowód jest i na fakturze (10.10.2026), i na jej korekcie (12.10.2026), obie przed terminem za wrzesień (26.10). Po
    # wycofaniu dowodu z faktury najwcześniejszy dowód to 12.10, więc 0 % zostaje w 09/2026 i wykazanie się nie zmienia.
    # Złożony JPK za wrzesień nie wymaga korekty, więc komunikat o korekcie milczy, a nazywa drugi dowód.
    _cfg, conn = cfg_i_baza
    korzen = _faktura(conn, 1, data="2026-09-15", pozycje=(("0 WDT", "1000.00"),))
    korekta = _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "600.00"),), typ=2,
    )
    _dowod(conn, korzen, "WDT", date(2026, 10, 10))
    _dowod(conn, korekta, "WDT", date(2026, 10, 12))
    _zloz_jpk_v7m(conn, _OKRES)

    tekst = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=korzen, uzasadnienie="Dokument innej wysyłki"
    )
    assert f"id={korekta}" in tekst
    assert "złożono" not in tekst


def _mieszana_eksport_i_usluga(conn) -> int:
    """Faktura PLN z 15.09.2026: eksport 0 EX 10 000,00 zł i usługa 23 % 1000,00 zł na jednym wierszu rejestru."""
    return _faktura(
        conn, 5, data="2026-09-15", nabywca_nip="123456789", kod="US",
        pozycje=(("0 EX", "10000.00"), ("23", "1000.00")),
    )


def test_eksport_z_dowodem_w_terminie_nie_jest_brakiem_skrzynki(cfg_i_baza):
    # Eksport 2000 zł z 15.09.2026, dowód 10.10.2026: przed terminem deklaracji za wrzesień (26.10.2026),
    # więc 0 % za wrzesień i nic do zgłoszenia w skrzynce. Ta ścieżka wcześniej rzucała NameError,
    # a skrzynka połyka wyjątek, więc całe źródło „Wywóz towarów UE” znikało.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 10, 10), dokument="CMR 3/2026"
    )
    assert nabycie.brakujace_wywozu(conn, date(2026, 10, 15)) == ()
    assert jpk_dane.zbierz(conn, _OKRES).k_22 == Decimal("2000.00")


def test_mieszana_faktura_eksport_i_usluga_23_idzie_jednym_wierszem_jpk(cfg_i_baza):
    # Dowód wywozu 10.10.2026 przed terminem deklaracji za wrzesień (26.10.2026): eksport wykazany za
    # wrzesień ze stawką 0 % (K_22 10 000,00). Usługa 23 % należy do września: K_19 1000,00, K_20 230,00.
    # Wiersz z k_21/k_22 nie wpada do zwykłego odczytu JPK, więc tę część niesie tylko wywóz: obie kwoty
    # muszą wyjść w jednym wierszu ewidencji.
    _cfg, conn = cfg_i_baza
    faktura = _mieszana_eksport_i_usluga(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 10, 10), dokument="CMR 9/2026"
    )
    dane = jpk_dane.zbierz(conn, _OKRES)
    wiersze = [w for w in dane.sprzedaz if w.kwoty.keys() & {"k_19", "k_20", "k_22"}]
    assert len(wiersze) == 1
    assert wiersze[0].kwoty == {"k_22": Decimal("10000.00"), "k_19": Decimal("1000.00"), "k_20": Decimal("230.00")}
    assert dane.k_22 == Decimal("10000.00")
    assert dane.k_19 == Decimal("1000.00")
    assert dane.k_20 == Decimal("230.00")


def test_mieszana_faktura_wywoz_w_innym_okresie_rozdziela_czesci(cfg_i_baza):
    # Dowód eksportu 20.11.2026: po terminie za wrzesień (26.10.2026), przed terminem za październik
    # (25.11.2026). Eksport idzie za październik (art. 41 ust. 7). Usługa 23 % zostaje we wrześniu i nie
    # może zniknąć z JPK ani przejść do października.
    _cfg, conn = cfg_i_baza
    faktura = _mieszana_eksport_i_usluga(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 11, 20), dokument="CMR 9/2026"
    )
    wrzesien = jpk_dane.zbierz(conn, _OKRES)
    assert wrzesien.k_19 == Decimal("1000.00")
    assert wrzesien.k_20 == Decimal("230.00")
    assert wrzesien.k_22 == Decimal("0")
    pazdziernik = jpk_dane.zbierz(conn, "2026-10")
    assert pazdziernik.k_22 == Decimal("10000.00")
    assert pazdziernik.k_19 == Decimal("0")


def test_wdt_kwartalny_dowod_w_terminie_idzie_do_miesiaca_powstania(cfg_i_baza_bez_profilu):
    # WDT 1000 zł z 10.01.2026, podatnik kwartalny, dowód 10.02.2026: przed terminem pliku za styczeń (25.02)
    # i przed terminem deklaracji za I kwartał (27.04). Ewidencja i VAT-UE są za styczeń, deklaracja kwartalna
    # (suma trzech miesięcy) wykazuje 1000 zł raz.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _faktura(conn, 1, data="2026-01-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 2, 10), dokument="CMR 1/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-01").k_21 == Decimal("1000.00")
    assert jpk_dane.zbierz(conn, "2026-03").k_21 == Decimal("0")
    kwartal = jpk_dane.zbierz_kwartal(conn, "2026-03")
    assert kwartal.miesiac.k_21 == Decimal("0")
    assert kwartal.kwartal_dane.k_21 == Decimal("1000.00")
    assert vat_dane.zbierz(conn, "2026-01").pozycje == {("WDT", "DE", "123456789", 1): 1000}
    assert vat_dane.zbierz(conn, "2026-03").pozycje == {}


def test_eksport_kwartalny_z_dowodem_w_terminie_idzie_do_miesiaca_powstania(cfg_i_baza_bez_profilu):
    # Eksport 10 000 zł z 10.07.2026, podatnik kwartalny, dowód 10.08.2026: przed terminem pliku za lipiec (25.08)
    # i przed terminem deklaracji za III kwartał (26.10). Ewidencja ujmuje eksport za lipiec (objaśnienia do JPK,
    # cz. II pkt 13), a suma kwartału w deklaracji zostaje ta sama.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _faktura(conn, 1, data="2026-07-10", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "10000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 8, 10), dokument="CMR 1/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-07").k_22 == Decimal("10000.00")
    assert jpk_dane.zbierz(conn, "2026-09").k_22 == Decimal("0")
    kwartal = jpk_dane.zbierz_kwartal(conn, "2026-09")
    assert kwartal.miesiac.k_22 == Decimal("0")
    assert kwartal.kwartal_dane.k_22 == Decimal("10000.00")
    assert nabycie.brakujace_wywozu(conn, date(2026, 8, 15)) == ()


def test_eksport_kwartalny_dowod_po_terminie_pliku_miesiaca_wymaga_korekty(cfg_i_baza_bez_profilu):
    # Eksport 10 000 zł z 10.07.2026, dowód 10.09.2026: po terminie pliku za lipiec (25.08), przed terminem
    # deklaracji za III kwartał (26.10). Eksport jest w ewidencji za lipiec ze stawką 0 %, więc plik za lipiec
    # złożony bez niego wymaga korekty, a skrzynka to wskazuje.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _faktura(conn, 1, data="2026-07-10", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "10000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 9, 10), dokument="CMR 1/2026"
    )
    assert jpk_dane.zbierz(conn, "2026-07").k_22 == Decimal("10000.00")
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 9, 15)) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    assert "za 2026-07" in korekty[0].komunikat
    assert korekty[0].naprawa == "złóż korektę JPK za 2026-07, jeśli plik już poszedł"


def test_eksport_po_terminie_korekta_0_proc_znika_dopiero_po_drugim_zlozeniu_po_wpisie(cfg_i_baza):
    # Eksport 10 000 zł z 10.07.2026 (miesięcznie), dowód 10.10.2026: po terminie lipca (25.08) i sierpnia (25.09). Lipiec
    # wykazano ze stawką krajową, a 0 % wykazuje się korektą za październik, czyli za okres otrzymania dowodu (art. 41 ust. 9).
    # Program tej korekty nie generuje, więc pozycja ręczna znika dopiero po złożeniu JPK za październik, które nie jest
    # pierwszym złożeniem za październik. Złożenia z 2099 r. są po wpisie dowodu (wpis to dziś), więc pierwsze z nich
    # pozycji nie zamyka, drugie już tak.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-07-10", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "10000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 10, 10), dokument="CMR 1/2026"
    )
    dzisiaj = date(2026, 10, 15)
    identyfikator = f"wywoz:{faktura}:korekta"
    korekty = [p for p in nabycie.brakujace_wywozu(conn, dzisiaj) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    assert korekty[0].okres_korekty == "2026-10"
    assert korekty[0].kolejne_zlozenie is True
    assert korekty[0].naprawa == "korekta 0 % za 2026-10 (wykonaj ręcznie)"

    _zloz_jpk_v7m_recznie(conn, "2026-10", "2099-06-10")
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_wywozu(conn, dzisiaj) if p.identyfikator == identyfikator] == [
        identyfikator
    ]

    _zloz_jpk_v7m_recznie(conn, "2026-10", "2099-06-11")
    assert [p.identyfikator for p in uslugi_skrzynka._pozycje_wywozu(conn, dzisiaj) if p.identyfikator == identyfikator] == []
    # Filtr złożeń należy do skrzynki: wynik `brakujace_wywozu` zostaje ten sam.
    assert len([p for p in nabycie.brakujace_wywozu(conn, dzisiaj) if p.rodzaj_pozycji == "korekta"]) == 1


def test_usluga_np_ii_z_wdt_bez_dowodu_zostaje_w_vat_ue(cfg_i_baza):
    # Faktura PLN: WDT 1000 zł i usługa np II 500 zł dla nabywcy z numerem VAT UE z Niemiec, z 10.01.2026.
    # Bez dowodu wywozu WDT nie wchodzi do informacji za styczeń (art. 42 ust. 1 pkt 2), ale usługa np II
    # (art. 100 ust. 1 pkt 4) zostaje. Dowód 10.02.2026, przed terminem za styczeń (25.02), dodaje WDT obok niej.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn, 1, data="2026-01-10", nabywca_nip="123456789", kod="DE",
        pozycje=(("0 WDT", "1000.00"), ("np II", "500.00")),
    )
    assert vat_dane.zbierz(conn, "2026-01").pozycje == {("USL", "DE", "123456789", 0): 500}
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 2, 10), dokument="CMR 1/2026"
    )
    assert vat_dane.zbierz(conn, "2026-01").pozycje == {
        ("WDT", "DE", "123456789", 1): 1000,
        ("USL", "DE", "123456789", 0): 500,
    }


def test_wnt_z_numerem_dluzszym_niz_12_znakow_odmawia_zapisu(cfg_i_baza):
    # DE z trzema nadmiarowymi cyframi: 15 znaków bez prefiksu, a XSD TNrVatUE przyjmuje 12.
    _cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn, nr_vat="DE123456789012345")
    assert blad.value.kod == "rejestr_vat.nabycie_wnt_nr"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def test_wnt_z_zlym_numerem_w_bazie_blokuje_vat_ue_z_id_i_daje_sie_usunac(cfg_i_baza):
    # Wiersz z numerem spoza XSD (np. sprzed kontroli): VAT-UE odmawia z id, a po usunięciu okres jest pusty.
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET nr_kontrahenta = '123456789012345'")
    conn.commit()
    with pytest.raises(VatUeError) as blad:
        vat_dane.zbierz(conn, _OKRES)
    assert blad.value.kod == "vat_ue.wnt_zly_numer"
    assert "id=1" in str(blad.value)
    assert "rejestr-vat nabycie-usun --id 1" in str(blad.value)

    uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=1)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0
    assert vat_dane.zbierz(conn, _OKRES).pozycje == {}


def test_usuniecie_nabycia_zostawia_pelny_wiersz_w_dzienniku(cfg_i_baza):
    # Usunięcie kasuje wiersz, a dziennik niesie jego całość (dane_przed), więc da się ustalić, co zniknęło.
    # Dane fikcyjne: WNT 1000 EUR z 10.09.2026, dowód DE-FV/2026/9, dostawca Muster GmbH, kurs 4,30.
    _cfg, conn = cfg_i_baza
    _wnt(conn)

    uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=1)

    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0
    wpisy = conn.execute(
        "SELECT encja_id, dane_przed FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_usuniete'"
    ).fetchall()
    assert len(wpisy) == 1 and wpisy[0][0] == 1
    assert '"dowod": "DE-FV/2026/9"' in wpisy[0][1]
    assert '"nazwa_kontrahenta": "Muster GmbH"' in wpisy[0][1]


def _zloz_vat_ue(conn, okres: str) -> None:
    zlozenie_id = conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'VAT-UE', ?, '2026-10-10', 'przyjete', 'recznie')",
        (okres,),
    ).lastrowid
    conn.execute(
        "INSERT INTO vat_ue_informacja (okres, rodzaj, sciezka_xml, sha256, zlozenie_id) "
        "VALUES (?, 'VAT-UE', 'vat-ue.xml', ?, ?)",
        (okres, "a" * 64, zlozenie_id),
    )
    conn.commit()


def test_import_po_zlozonej_vat_ue_da_sie_usunac_a_wnt_nie(cfg_i_baza):
    # VAT-UE obejmuje tylko WNT. Import 1000 zł (dowód PL-ZC/2026/9, dopuszczony 10.09.2026) nie wchodzi do
    # informacji, więc złożona VAT-UE za wrzesień nie blokuje jego usunięcia. WNT z tego samego okresu zostaje.
    _cfg, conn = cfg_i_baza
    nabycie.zapisz_import(
        conn,
        dowod="PL-ZC/2026/9",
        nazwa_dostawcy="Import Co",
        data_dopuszczenia=date(2026, 9, 10),
        kwota=Decimal("1000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=False,
    )
    _wnt(conn)
    _zloz_vat_ue(conn, _OKRES)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=2)
    assert blad.value.kod == "rejestr_vat.nabycie_po_zlozeniu"

    uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=1)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


def test_wnt_po_przyjetym_jpk_v7k_nie_znika_przy_usunieciu(cfg_i_baza):
    # Kwartalny podatnik ma przyjęty JPK_V7K za wrzesień z wierszem WNT. Usunięcie wiersza zmieniłoby plik,
    # który urząd już ma, więc usunięcie odmawia i wiersz zostaje. Dane fikcyjne: WNT 1000 EUR z 10.09.2026,
    # kurs 4,30 (4300 zł), złożenie JPK_V7K za 2026-09 przyjęte. Przed poprawką blokada patrzyła tylko na V7M.
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7K', '2026-09', '2026-10-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=1)

    assert blad.value.kod == "rejestr_vat.nabycie_po_zlozeniu"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


def test_wdt_kwartalny_vat_ue_po_miesiacach_a_deklaracja_kwartalu_bez_zmian(cfg_i_baza_bez_profilu):
    # Zlecenie: WDT z dowodami w terminie, lipiec 10 000 zł, sierpień 20 000 zł, wrzesień 30 000 zł.
    # Dowody 10.08, 10.09 i 10.10 są przed terminem pliku za dany miesiąc (25.08 i 25.09, a za wrzesień 26.10,
    # bo 25.10 to niedziela) i przed terminem deklaracji za III kwartał. VAT-UE idzie za miesiąc powstania
    # obowiązku. Deklaracja kwartalna, czyli suma trzech miesięcy, nadal wykazuje 60 000 zł.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    for nr, data, dowod in (
        (1, "2026-07-10", date(2026, 8, 10)),
        (2, "2026-08-10", date(2026, 9, 10)),
        (3, "2026-09-10", date(2026, 10, 10)),
    ):
        faktura = _faktura(
            conn, nr, data=data, nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", f"{nr}0000.00"),)
        )
        nabycie.zapisz_dowod(
            conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=dowod, dokument=f"CMR {nr}/2026"
        )
    assert vat_dane.zbierz(conn, "2026-07").pozycje == {("WDT", "DE", "123456789", 1): 10000}
    assert vat_dane.zbierz(conn, "2026-08").pozycje == {("WDT", "DE", "123456789", 1): 20000}
    assert vat_dane.zbierz(conn, "2026-09").pozycje == {("WDT", "DE", "123456789", 1): 30000}
    assert jpk_dane.zbierz(conn, "2026-07").k_21 == Decimal("10000.00")
    assert jpk_dane.zbierz(conn, "2026-08").k_21 == Decimal("20000.00")
    kwartal = jpk_dane.zbierz_kwartal(conn, "2026-09")
    assert kwartal.miesiac.k_21 == Decimal("30000.00")
    assert kwartal.kwartal_dane.k_21 == Decimal("60000.00")


def test_wdt_kwartalny_dowod_po_terminie_pliku_wymaga_korekty_pliku(cfg_i_baza_bez_profilu):
    # WDT 1000 zł z 10.01.2026, dowód 10.03.2026: po terminie pliku za styczeń (25.02), przed terminem deklaracji
    # za I kwartał (27.04). Dostawa jest już w ewidencji za styczeń ze stawką 0 %, więc plik za styczeń złożony
    # bez niej wymaga korekty. Program to wskazuje, a VAT-UE za styczeń już ma tę pozycję.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
    faktura = _faktura(conn, 1, data="2026-01-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 3, 10), dokument="CMR 1/2026"
    )
    korekty = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 4, 1)) if p.rodzaj_pozycji == "korekta"]
    assert len(korekty) == 1
    assert "za 2026-01" in korekty[0].komunikat
    assert "za 2026-03" in korekty[0].komunikat
    assert korekty[0].naprawa == (
        "złóż korektę JPK za 2026-01 (jeśli plik już poszedł); "
        "złóż VAT-UE za 2026-01, a jeśli była już złożona, korektę VAT-UEK za 2026-01"
    )
    assert vat_dane.zbierz(conn, "2026-01").pozycje == {("WDT", "DE", "123456789", 1): 1000}


def _wnt_druga_stawka(
    conn, *, stawka: str = "5", kurs: Decimal = Decimal("4.30"), kwota: str = "500", srodek_trwaly: bool | None = None
):
    return nabycie.zapisz_wnt(
        conn,
        dowod="DE-FV/2026/9",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 9, 10),
        data_wystawienia=date(2026, 9, 10),
        waluta="EUR",
        kwota=Decimal(kwota),
        stawka_vat=stawka,
        prawo_do_odliczenia="pelne",
        kurs=kurs,
        tabela_nbp="173/A/NBP/2026",
        srodek_trwaly=srodek_trwaly,
    )


def test_dwie_stawki_jednego_dokumentu_wchodza_osobno_a_jpk_laczy_je(cfg_i_baza):
    # WNT 1000 EUR x 4,30 = 4 300,00 zł, VAT 23 % = 989,00 zł. Ta sama faktura, 500 EUR x 4,30 = 2 150,00 zł,
    # VAT 5 % = 107,50 zł. Razem netto 6 450,00 zł, VAT 1 096,50 zł (pełne prawo), jeden wiersz dokumentu.
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    druga = _wnt_druga_stawka(conn)
    assert druga.netto_pln == Decimal("2150.00")
    assert druga.podatek_pln == Decimal("107.50")
    wiersze = nabycie.wiersze_okresu(conn, "2026-09")
    assert len(wiersze) == 2
    (dokument,) = nabycie.zgrupuj_dokumenty(wiersze)
    assert dokument.netto_pln == Decimal("6450.00")
    assert dokument.podatek_pln == Decimal("1096.50")
    assert dokument.vat_do_odliczenia_pln == Decimal("1096.50")


def test_druga_stawka_z_innym_kursem_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt_druga_stawka(conn, kurs=Decimal("4.40"))
    assert blad.value.kod == "rejestr_vat.nabycie_dokument"


def test_korekta_w_tym_samym_okresie_zmniejsza_netto_i_vat(cfg_i_baza):
    # WNT 1000 EUR x 4,30 = 4 300,00 zł, VAT 989,00 zł. Zwrot 200 EUR x 4,30 = 860,00 zł, VAT 23 % = 197,80 zł,
    # w tym samym wrześniu: wiersz korekty -860,00 / -197,80, a okres ma netto 3 440,00 zł.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    assert korekta.okres == "2026-09"
    assert korekta.netto_pln == Decimal("-860.00")
    assert korekta.podatek_pln == Decimal("-197.80")
    assert korekta.vat_do_odliczenia_pln == Decimal("-197.80")
    netto_okresu = sum((w.netto_pln for w in nabycie.wiersze_okresu(conn, "2026-09")), Decimal(0))
    assert netto_okresu == Decimal("3440.00")


def test_jedna_nota_korygujaca_dwa_nabycia_z_ta_sama_stawka(cfg_i_baza):
    # Dwa WNT z września po 1000 EUR x 4,30 = 4 300,00 zł, VAT 23 % = 989,00 zł. Jedna nota dostawcy DE-KOR/2026/1 zmniejsza
    # każde o 200 EUR: 200 x 4,30 = 860,00 zł, VAT 23 % = 197,80 zł. Przed migracją 0481 druga nota odmawiała jako duplikat.
    # Ta sama nota drugi raz do tego samego nabycia dalej odmawia. JPK za wrzesień ma jeden wiersz noty:
    # netto -860,00 + -860,00 = -1 720,00 zł, VAT -197,80 + -197,80 = -395,60 zł.
    _cfg, conn = cfg_i_baza
    pierwsze = _wnt(conn, dowod="DE-FV/2026/9")
    drugie = _wnt(conn, dowod="DE-FV/2026/10")
    for nabycie_id in (pierwsze.id, drugie.id):
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=nabycie_id,
            dowod="DE-KOR/2026/1",
            data_wystawienia=date(2026, 9, 20),
            kwota=Decimal("200"),
            przyczyna_od_wystawienia=True,
        )
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=drugie.id,
            dowod="DE-KOR/2026/1",
            data_wystawienia=date(2026, 9, 20),
            kwota=Decimal("100"),
            przyczyna_od_wystawienia=True,
        )
    assert blad.value.kod == "rejestr_vat.nabycie_duplikat"

    nota = [w for w in nabycie.zgrupuj_dokumenty(nabycie.wiersze_okresu(conn, _OKRES)) if w.dowod == "DE-KOR/2026/1"]
    assert len(nota) == 1
    assert (nota[0].netto_pln, nota[0].podatek_pln) == (Decimal("-1720.00"), Decimal("-395.60"))


def test_proporcja_korekty_liczy_sie_z_roku_nabycia_pierwotnego(cfg_i_baza, monkeypatch):
    # WNT z 10.09.2026 i jego korekta z przyczyną w styczniu 2027. Proporcję art. 90 dostaje cała rodzina nabycia, a prawo
    # dotyczy towaru z nabycia pierwotnego, więc rok to 2026, nie rok noty. Test podmienia funkcję proporcji roku, żeby
    # zobaczyć, z jakim rokiem program o nią pyta.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2027/1",
        data_wystawienia=date(2027, 1, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2027, 1, 4),
        dzisiaj=date(2027, 1, 10),
    )
    assert nabycie.rok_obowiazku(conn, korekta.id) == 2026

    lata: list[int] = []

    def proporcja_roku(_conn, rok, _szacunek, _kod):
        lata.append(rok)
        return Decimal("0.5"), "szacunek_ust8"

    monkeypatch.setattr(korekty_vat, "proporcja_roku_albo_szacunek", proporcja_roku)
    uslugi_towary_ue.ustaw_odliczenie(
        conn,
        kontekst=kontekst_testowy(),
        nabycie_id=korekta.id,
        odliczenie="proporcja-art90",
        proporcja_szacunkowa="0.5",
        srodek_trwaly="nie",
    )
    assert lata == [2026]
    proporcja = conn.execute(
        "SELECT proporcja_odliczenia FROM rejestr_vat_nabycie_towarow WHERE id = ?", (pierwotne.id,)
    ).fetchone()[0]
    assert proporcja == "0.5"


def test_korekta_z_przyczyna_pozniej_idzie_do_okresu_przyczyny(cfg_i_baza):
    # Nabycie 1000 EUR z września (4 300,00 zł). Nota z 5 października, przyczyna powstała 3 października:
    # korekta 200 EUR x 4,30 = -860,00 zł idzie do października, a wrześniowa podstawa zostaje 4 300,00 zł.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/2",
        data_wystawienia=date(2026, 10, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 10, 3),
    )
    assert korekta.okres == "2026-10"
    assert korekta.netto_pln == Decimal("-860.00")
    netto_wrzesnia = sum((w.netto_pln for w in nabycie.wiersze_okresu(conn, _OKRES)), Decimal(0))
    assert netto_wrzesnia == Decimal("4300.00")


def test_korekta_pomylka_od_poczatku_zostaje_w_okresie_nabycia(cfg_i_baza):
    # Nota z 5 października, ale przyczyna istniała od wystawienia nabycia (pomyłka od początku): okres wrześniowy.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/2",
        data_wystawienia=date(2026, 10, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    assert korekta.okres == _OKRES
    assert conn.execute(
        "SELECT data_obowiazku FROM rejestr_vat_nabycie_towarow WHERE id = ?", (korekta.id,)
    ).fetchone()[0] == "2026-09-10"


def test_korekta_bez_odpowiedzi_o_przyczyne_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=pierwotne.id,
            dowod="DE-KOR/2026/2",
            data_wystawienia=date(2026, 10, 5),
            kwota=Decimal("200"),
        )
    assert blad.value.kod == "rejestr_vat.nabycie_korekta_przyczyna"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow WHERE koryguje_id IS NOT NULL").fetchone()[0] == 0


def test_korekta_przyczyna_poza_zakresem_nabycia_i_noty_odmawia(cfg_i_baza):
    # Obowiązek nabycia 10.09.2026. Przyczyna 30.08 jest przed nim, przyczyna 25.09 po dacie noty 20.09.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    for data_przyczyny in (date(2026, 8, 30), date(2026, 9, 25)):
        with pytest.raises(NieprawidloweDaneError) as blad:
            nabycie.zapisz_korekte(
                conn,
                nabycie_id=pierwotne.id,
                dowod="DE-KOR/2026/2",
                data_wystawienia=date(2026, 9, 20),
                kwota=Decimal("200"),
                przyczyna_od_wystawienia=False,
                data_przyczyny=data_przyczyny,
            )
        assert blad.value.kod == "rejestr_vat.nabycie_korekta_przyczyna"


def test_korekta_tak_z_data_przyczyny_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=pierwotne.id,
            dowod="DE-KOR/2026/2",
            data_wystawienia=date(2026, 10, 5),
            kwota=Decimal("200"),
            przyczyna_od_wystawienia=True,
            data_przyczyny=date(2026, 10, 3),
        )
    assert blad.value.kod == "rejestr_vat.nabycie_korekta_przyczyna"


def test_korekta_ponad_podstawe_odmawia(cfg_i_baza):
    # 1001 EUR x 4,30 = 4 304,30 zł > 4 300,00 zł nabycia.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=pierwotne.id,
            dowod="DE-KOR/2026/3",
            data_wystawienia=date(2026, 9, 20),
            kwota=Decimal("1001"),
            przyczyna_od_wystawienia=True,
        )
    assert blad.value.kod == "rejestr_vat.nabycie_korekta_kwota"


def test_korekta_w_walucie_idzie_po_kursie_pierwotnym_bez_podawania_kursu(cfg_i_baza):
    # WNT 1000 EUR x 4,30 = 4 300,00 zł. Zwrot 200 EUR bez kursu: 200 x 4,30 = 860,00 zł, VAT 23 % = 197,80 zł.
    # Wiersz korekty niesie kurs i tabelę nabycia pierwotnego (art. 31b ust. 1 ustawy o VAT).
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/7",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    assert korekta.netto_pln == Decimal("-860.00")
    assert korekta.podatek_pln == Decimal("-197.80")
    kurs_i_tabela = conn.execute(
        "SELECT kurs, tabela_nbp FROM rejestr_vat_nabycie_towarow WHERE id = ?", (korekta.id,)
    ).fetchone()
    assert tuple(kurs_i_tabela) == ("4.30", "173/A/NBP/2026")


def test_limit_korekt_liczy_sie_w_walucie_nabycia(cfg_i_baza):
    # Nabycie 1000 EUR x 4,30 = 4 300,00 zł. Korekta 600 EUR idzie po kursie (2 580,00 zł). Nota 400 EUR zamyka kwotę
    # w walucie, więc dostaje resztę złotych: 4 300,00 - 2 580,00 = 1 720,00 zł. Kolejny 1 EUR odmawia: w walucie zostało 0 EUR.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    nabycie.zapisz_korekte(
        conn, nabycie_id=pierwotne.id, dowod="DE-KOR/2026/8", data_wystawienia=date(2026, 9, 20), kwota=Decimal("600"), przyczyna_od_wystawienia=True
    )
    nabycie.zapisz_korekte(
        conn, nabycie_id=pierwotne.id, dowod="DE-KOR/2026/9", data_wystawienia=date(2026, 9, 21), kwota=Decimal("400"), przyczyna_od_wystawienia=True
    )
    netto_okresu = sum((w.netto_pln for w in nabycie.wiersze_okresu(conn, _OKRES)), Decimal(0))
    assert netto_okresu == Decimal("0.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn, nabycie_id=pierwotne.id, dowod="DE-KOR/2026/10", data_wystawienia=date(2026, 9, 22), kwota=Decimal("1"), przyczyna_od_wystawienia=True
        )
    assert blad.value.kod == "rejestr_vat.nabycie_korekta_kwota"
    assert "0.00 EUR" in str(blad.value)


def test_nota_zamykajaca_kwote_w_walucie_zeruje_netto_i_vat(cfg_i_baza):
    # Nabycie 100 EUR x 4,1235 = 412,35 zł, VAT 23 % = 94,84 zł (412,35 x 23 % = 94,8405).
    # Nota 50 EUR: 50 x 4,1235 = 206,175 zł, zaokrąglone w górę do 206,18 zł; VAT 206,18 x 23 % = 47,42 zł (47,4214).
    # Druga nota 50 EUR zamyka kwotę w walucie: netto 412,35 - 206,18 = 206,17 zł, VAT 94,84 - 47,42 = 47,42 zł.
    # Suma netto i VAT wraca do zera. Trzecia nota 1 EUR odmawia: w walucie zostało 0,00 EUR.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn, kwota="100", kurs=Decimal("4.1235"))
    assert pierwotne.netto_pln == Decimal("412.35")
    assert pierwotne.podatek_pln == Decimal("94.84")
    pierwsza = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("50"),
        przyczyna_od_wystawienia=True,
    )
    druga = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/2",
        data_wystawienia=date(2026, 9, 21),
        kwota=Decimal("50"),
        przyczyna_od_wystawienia=True,
    )
    assert (pierwsza.netto_pln, pierwsza.podatek_pln) == (Decimal("-206.18"), Decimal("-47.42"))
    assert (druga.netto_pln, druga.podatek_pln) == (Decimal("-206.17"), Decimal("-47.42"))
    wiersze = nabycie.wiersze_okresu(conn, _OKRES)
    assert sum((w.netto_pln for w in wiersze), Decimal(0)) == Decimal("0.00")
    assert sum((w.podatek_pln for w in wiersze), Decimal(0)) == Decimal("0.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=pierwotne.id,
            dowod="DE-KOR/2026/3",
            data_wystawienia=date(2026, 9, 22),
            kwota=Decimal("1"),
            przyczyna_od_wystawienia=True,
        )
    assert blad.value.kod == "rejestr_vat.nabycie_korekta_kwota"
    assert "0.00 EUR" in str(blad.value)


def test_korekta_w_zlozonym_okresie_zapisuje_w_dzienniku_okres_walute_i_potwierdzenie(cfg_i_baza):
    # Nota 200 EUR z 5.10.2026 z przyczyną od wystawienia (okres 09/2026, złożony JPK): wpis dziennika niesie
    # okres, datę obowiązku, id nabycia pierwotnego, walutę, kwotę w walucie, kurs i potwierdzenie korekty.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    _zloz_jpk_v7m(conn, _OKRES)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/5",
        data_wystawienia=date(2026, 10, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
        potwierdzono_korekte_jpk=True,
    )
    assert korekta.zlozony_okres is True
    przed, po = _dziennik_nabycia(conn, "rejestr_vat_nabycie_zapisane")[-1]
    assert przed is None
    assert po == {
        "rodzaj": "WNT",
        "dowod": "DE-KOR/2026/5",
        "netto_pln": "-860.00",
        "podatek_pln": "-197.80",
        "stawka_vat": "23",
        "prawo_do_odliczenia": "pelne",
        "vat_do_odliczenia_pln": "-197.80",
        "srodek_trwaly": False,
        "okres": "2026-09",
        "data_obowiazku": "2026-09-10",
        "koryguje_id": pierwotne.id,
        "waluta": "EUR",
        "kwota_waluty": "-200",
        "kurs": "4.30",
        "data_zaplaty": None,
        "potwierdzono_korekte_jpk": True,
    }


def test_nota_wczesniejsza_niz_nabycie_i_z_przyszlosci_odmawia_przed_zapisem(cfg_i_baza):
    # Nabycie z 10.09.2026. Nota 09.09.2026 jest przed nim. Nota 05.10.2026 jest z przyszłości, gdy dziś jest 04.10.2026.
    # Nota z dzisiejszej daty przechodzi; `dzisiaj` liczy się tak jak w `zapisz_dowod`.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    for data_noty, dzis in ((date(2026, 9, 9), None), (date(2026, 10, 5), date(2026, 10, 4))):
        with pytest.raises(NieprawidloweDaneError) as blad:
            nabycie.zapisz_korekte(
                conn,
                nabycie_id=pierwotne.id,
                dowod="DE-KOR/2026/6",
                data_wystawienia=data_noty,
                kwota=Decimal("200"),
                przyczyna_od_wystawienia=True,
                dzisiaj=dzis,
            )
        assert blad.value.kod == "rejestr_vat.nabycie_korekta_data_noty"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow WHERE koryguje_id IS NOT NULL").fetchone()[0] == 0
    dzisiejsza = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/6",
        data_wystawienia=date(2026, 10, 4),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
        dzisiaj=date(2026, 10, 4),
    )
    assert dzisiejsza.netto_pln == Decimal("-860.00")


def test_korekta_nabycia_daje_pozycje_vat_ue_po_korekcie(cfg_i_baza):
    # WNT 4 300,00 zł minus korekta 200 EUR x 4,30 = 860,00 zł w tym samym wrześniu: pozycja VAT-UE 3 440 zł.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    assert vat_dane.zbierz(conn, _OKRES).pozycje == {("WNT", "DE", "123456789", 1): 3440}


def test_korekta_wnt_z_pozniejsza_przyczyna_zmienia_vat_ue_za_okres_nabycia(cfg_i_baza):
    # WNT z września 4 300,00 zł, korekta 200 EUR x 4,30 = 860,00 zł z przyczyną 3 października i nowe WNT z października
    # 500 EUR x 4,30 = 2 150,00 zł od tego samego dostawcy. VAT-UE: wrzesień 4 300 - 860 = 3 440 zł, październik 2 150 zł.
    # W JPK korekta zostaje w październiku: podstawa WNT 2 150 - 860 = 1 290,00 zł.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/2",
        data_wystawienia=date(2026, 10, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 10, 3),
        dzisiaj=date(2026, 10, 6),
    )
    nabycie.zapisz_wnt(
        conn,
        dowod="DE-FV/2026/20",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy=date(2026, 10, 12),
        data_wystawienia=date(2026, 10, 12),
        waluta="EUR",
        kwota=Decimal("500"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        kurs=Decimal("4.30"),
        tabela_nbp="195/A/NBP/2026",
        srodek_trwaly=False,
    )

    assert vat_dane.zbierz(conn, _OKRES).pozycje == {("WNT", "DE", "123456789", 1): 3440}
    assert vat_dane.zbierz(conn, "2026-10").pozycje == {("WNT", "DE", "123456789", 1): 2150}
    assert sum((w.netto_pln for w in nabycie.wiersze_okresu(conn, "2026-10")), Decimal(0)) == Decimal("1290.00")


def test_korekta_wnt_nie_usuwa_sie_po_zlozeniu_vat_ue_za_okres_nabycia(cfg_i_baza):
    # Korekta należy do października w JPK, ale zmienia VAT-UE za wrzesień. Złożona informacja za wrzesień blokuje usunięcie.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/2",
        data_wystawienia=date(2026, 10, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 10, 3),
        dzisiaj=date(2026, 10, 6),
    )
    _zloz_vat_ue(conn, _OKRES)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=korekta.id)
    assert blad.value.kod == "rejestr_vat.nabycie_po_zlozeniu"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 2


def _zloz_jpk_v7m(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7M', ?, '2026-10-20', 'przyjete', 'recznie')",
        (okres,),
    )
    conn.commit()


def test_nowe_nabycie_w_zlozonym_okresie_odmawia_bez_potwierdzenia(cfg_i_baza):
    # JPK_V7M za wrzesień złożony: wpis z 10.09 nie wejdzie do pliku, więc odmowa z kodem i bez zapisu.
    _cfg, conn = cfg_i_baza
    _zloz_jpk_v7m(conn, _OKRES)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn)
    assert blad.value.kod == "rejestr_vat.nabycie_okres_zlozony"
    assert "--potwierdzam-korekte-jpk" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def test_nowe_nabycie_w_okresie_z_recznym_v7k_za_kwartal_odmawia_bez_potwierdzenia(cfg_i_baza):
    # Ręcznie odnotowany JPK_V7K za lipiec obejmuje cały kwartał (lipiec-wrzesień), więc wpis z 10.09 wymaga potwierdzenia
    # tak samo jak usunięcie nabycia z tego okresu (ta sama bramka `rv.jpk_blokuje_wiersz`).
    _cfg, conn = cfg_i_baza
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) VALUES "
        "('inny', 'JPK_V7K', '2026-07', '2026-10-25', 'przyjete', 'recznie')"
    )
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn)
    assert blad.value.kod == "rejestr_vat.nabycie_okres_zlozony"
    assert "--potwierdzam-korekte-jpk" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0
    wynik = _wnt(conn, potwierdzono_korekte_jpk=True)
    assert wynik.zlozony_okres is True


def test_bledne_nabycie_po_zlozeniu_wycofuje_sie_i_wpisuje_sie_poprawnie(cfg_i_baza):
    # Błędne WNT 1000 EUR (4 300,00 zł) przed złożeniem. Po JPK za wrzesień wycofanie działa, a poprawne
    # 1100 EUR x 4,30 = 4 730,00 zł, VAT 23 % = 1 087,90 zł, wchodzi tylko z potwierdzeniem korekty ewidencji.
    _cfg, conn = cfg_i_baza
    bledne = _wnt(conn)
    _zloz_jpk_v7m(conn, _OKRES)
    komunikat = uslugi_towary_ue.wycofaj_nabycie(
        conn, kontekst=kontekst_testowy(), nabycie_id=bledne.id, uzasadnienie="zła kwota"
    )
    assert "Złożone albo wysłane bez wyniku: JPK za 2026-09. Wpis zniknie" in komunikat
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn, kwota="1100")
    assert blad.value.kod == "rejestr_vat.nabycie_okres_zlozony"
    poprawne = _wnt(conn, kwota="1100", potwierdzono_korekte_jpk=True)
    assert poprawne.zlozony_okres is True
    assert poprawne.netto_pln == Decimal("4730.00")
    assert poprawne.podatek_pln == Decimal("1087.90")
    aktywne = conn.execute(
        "SELECT netto_pln FROM rejestr_vat_nabycie_towarow WHERE wycofane_dnia IS NULL"
    ).fetchall()
    assert [tuple(w) for w in aktywne] == [("4730.00",)]
    assert "art. 109 ust. 3e" in poprawne.uwaga_jpk


def test_wycofanie_korekty_nie_wymienia_pliku_za_okres_pierwotnego(cfg_i_baza):
    # WNT 1000 EUR z września (4 300,00 zł) i jego korekta 200 EUR z przyczyną w listopadzie, czyli wpis do JPK za listopad.
    # Złożono JPK za wrzesień, a za listopad nie. Wycofanie korekty zmienia tylko plik za listopad, więc komunikat nie może
    # wymieniać września. Informacja VAT-UE za wrzesień też się nie zmienia, bo korekta nie wchodzi do niej za listopad.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 11, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2026, 11, 3),
        dzisiaj=date(2026, 11, 10),
    )
    assert korekta.okres == "2026-11"
    _zloz_jpk_v7m(conn, _OKRES)

    komunikat = uslugi_towary_ue.wycofaj_nabycie(
        conn, kontekst=kontekst_testowy(), nabycie_id=korekta.id, uzasadnienie="zbyt wysoka kwota"
    )
    assert komunikat == f"Wycofano nabycie id={korekta.id} za 2026-11."


def test_wycofanie_nabycia_po_wysylce_bez_wyniku_ostrzega_jak_po_zlozeniu(cfg_i_baza, monkeypatch):
    # WNT 1000 EUR z września, JPK za wrzesień wysłany na bramkę produkcyjną bez wyniku. Usunięcie tego wpisu odmawia
    # (`jpk_blokuje_wiersz`), więc wycofanie także ma powiedzieć, że plik już poszedł i korekta jest ręczna. Bez tego
    # użytkownik dostawał samo „Wycofano” i nie wiedział, że urząd ma wpis.
    _cfg, conn = cfg_i_baza
    wnt = _wnt(conn)
    monkeypatch.setattr(rv, "wysylka_w_drodze_od", lambda _conn, _okres: True)

    komunikat = uslugi_towary_ue.wycofaj_nabycie(
        conn, kontekst=kontekst_testowy(), nabycie_id=wnt.id, uzasadnienie="zbyt wysoka kwota"
    )
    assert "Złożone albo wysłane bez wyniku: JPK za 2026-09. Wpis zniknie" in komunikat
    assert komunikat.endswith("program jej nie wysyła.")


def test_korekta_do_zlozonego_okresu_wymaga_potwierdzenia(cfg_i_baza):
    # Nabycie 1000 EUR w otwartym wrześniu, JPK za wrzesień złożony. Korekta z przyczyną od wystawienia (okres
    # nabycia) to nowy wiersz w złożonym okresie: bez potwierdzenia odmowa, z potwierdzeniem zapis.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    _zloz_jpk_v7m(conn, _OKRES)
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_korekte(
            conn,
            nabycie_id=pierwotne.id,
            dowod="DE-KOR/2026/5",
            data_wystawienia=date(2026, 10, 5),
            kwota=Decimal("200"),
            przyczyna_od_wystawienia=True,
        )
    assert blad.value.kod == "rejestr_vat.nabycie_okres_zlozony"
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/5",
        data_wystawienia=date(2026, 10, 5),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
        potwierdzono_korekte_jpk=True,
    )
    assert korekta.okres == _OKRES
    assert korekta.zlozony_okres is True


def test_grupa_zakupu_bierze_vat_z_wierszy_a_brak_odpada_przed_grupowaniem(cfg_i_baza):
    # Dokument DE-FV/2026/9: 1000 EUR x 4,30 = 4 300,00 zł (23 %, VAT 989,00 zł) i 500 EUR x 4,30 = 2 150,00 zł
    # (5 %, VAT 107,50 zł). Pierwszy wiersz ma prawo `brak` (stan z bazy, np. po zmianie jednej stawki), więc do
    # K_42/K_43 idzie tylko druga stawka: 2 150,00 i 107,50. Dotychczas pierwszy wiersz wyrzucał całą grupę.
    _cfg, conn = cfg_i_baza
    pierwsza = _wnt(conn)
    # Ten sam dokument, więc druga stawka dostaje tę samą odpowiedź o środku trwałym co pierwsza (bez niej JPK odmawia).
    _wnt_druga_stawka(conn, srodek_trwaly=False)
    conn.execute(
        "UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = 'brak', vat_do_odliczenia_pln = NULL WHERE id = ?",
        (pierwsza.id,),
    )
    conn.commit()
    dane = jpk_dane.zbierz(conn, _OKRES)
    assert (dane.k_42, dane.k_43) == (Decimal("2150.00"), Decimal("107.50"))


def test_ustaw_odliczenie_obejmuje_korekty_i_pozostale_stawki_dokumentu(cfg_i_baza):
    # Dokument: 4 300,00 zł (23 %) i 2 150,00 zł (5 %), korekta 200 EUR (-860,00 zł) w tym samym wrześniu.
    # Zmiana na `brak` przy jednym wierszu idzie na cały dokument i na korektę, bo korekta dziedziczy prawo.
    _cfg, conn = cfg_i_baza
    pierwsza = _wnt(conn)
    druga = _wnt_druga_stawka(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwsza.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    nabycie.ustaw_odliczenie(conn, nabycie_id=pierwsza.id, prawo_do_odliczenia="brak", proporcja=None, srodek_trwaly=False)
    wiersze = conn.execute(
        "SELECT id, prawo_do_odliczenia, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow ORDER BY id"
    ).fetchall()
    assert [tuple(w) for w in wiersze] == [
        (pierwsza.id, "brak", None),
        (druga.id, "brak", None),
        (korekta.id, "brak", None),
    ]


def test_dane_srodka_wskazuja_na_tabele_nabyc_po_przebudowie_i_znikaja_z_nabyciem(cfg_i_baza):
    # Migracja 0476 przebudowuje tabelę nabyć, na którą wskazuje klucz obcy danych środka (0472). Klucz ma prowadzić do
    # tabeli o właściwej nazwie, zapis danych ma przejść, a usunięcie nabycia zabiera je i zostawia w dzienniku.
    _cfg, conn = cfg_i_baza
    assert [w[2] for w in conn.execute("PRAGMA foreign_key_list('rejestr_vat_srodek_nabycia')")] == [
        "rejestr_vat_nabycie_towarow"
    ]
    wnt = _wnt(conn)
    conn.execute("INSERT INTO rejestr_vat_srodek_nabycia (nabycie_id, rok_oddania) VALUES (?, 2026)", (wnt.id,))
    conn.commit()

    nabycie.usun_nabycie(conn, nabycie_id=wnt.id)

    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_nabycia").fetchone()[0] == 0
    przed, _po = _dziennik_nabycia(conn, "rejestr_vat_nabycie_usuniete")[-1]
    assert przed is not None
    assert przed["srodek_nabycia"]["rok_oddania"] == 2026


def test_dane_srodka_z_korekta_nabycia_licza_kwoty_po_korekcie(cfg_i_baza):
    # Nabycie 4 300,00 zł i 989,00 zł VAT, korekta 200 EUR: -860,00 zł i -197,80 zł. Środek ma 3 440,00 zł i 791,20 zł VAT,
    # a korekta nie jest osobnym środkiem.
    _cfg, conn = cfg_i_baza
    wnt = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=wnt.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    conn.execute(
        "UPDATE rejestr_vat_nabycie_towarow SET srodek_trwaly = 1, prawo_do_odliczenia = 'czesciowe', "
        "proporcja_odliczenia = '0.5'"
    )
    conn.commit()

    wiersz = korekty_vat._nabycie_srodka(conn, wnt.id)
    assert (Decimal(wiersz["netto_pln"]), Decimal(wiersz["podatek_pln"])) == (Decimal("3440.00"), Decimal("791.20"))
    assert korekty_vat._nabycia_srodkow(conn) == [wnt.id]
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._nabycie_srodka(conn, korekta.id)
    assert blad.value.kod == "korekty.nabycie_korekta"


def test_srodek_trwaly_zmienia_tylko_wskazana_stawke_z_jej_korekta(cfg_i_baza):
    # Jedna faktura: maszyna (23 %, środek trwały) i materiały (5 %, nie), korekta maszyny. Zmiana prawa na wierszu
    # materiałów z odpowiedzią `nie` idzie na cały dokument, a maszyna i jej korekta zostają środkiem trwałym.
    # Dziennik ma stan przed każdego zmienionego wiersza.
    _cfg, conn = cfg_i_baza
    maszyna = _wnt(conn)
    materialy = _wnt_druga_stawka(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=maszyna.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET srodek_trwaly = 1 WHERE id IN (?, ?)", (maszyna.id, korekta.id))
    conn.commit()

    okresy = nabycie.ustaw_odliczenie(
        conn, nabycie_id=materialy.id, prawo_do_odliczenia="brak", proporcja=None, srodek_trwaly=False
    )

    assert okresy == (_OKRES,)
    assert [
        tuple(w)
        for w in conn.execute(
            "SELECT id, prawo_do_odliczenia, srodek_trwaly FROM rejestr_vat_nabycie_towarow ORDER BY id"
        )
    ] == [(maszyna.id, "brak", 1), (materialy.id, "brak", 0), (korekta.id, "brak", 1)]
    przed, _po = _dziennik_nabycia(conn, "rejestr_vat_nabycie_odliczenie")[-1]
    assert przed is not None
    assert [(w["id"], w["prawo_do_odliczenia"], w["srodek_trwaly"]) for w in przed["objete"]] == [
        (maszyna.id, "pelne", True), (materialy.id, "pelne", None), (korekta.id, "pelne", True)
    ]


def test_usun_nabycie_w_otwartym_okresie_zostawia_slad_w_dzienniku(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    nabycie.usun_nabycie(conn, nabycie_id=pierwotne.id)
    assert nabycie.wiersze_okresu(conn, "2026-09") == ()
    wpisy = conn.execute(
        "SELECT operacja, encja_id FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_usuniete'"
    ).fetchall()
    assert [tuple(w) for w in wpisy] == [("rejestr_vat_nabycie_usuniete", pierwotne.id)]


def test_nabycie_z_korekta_nie_usuwa_sie_przed_korekta(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.usun_nabycie(conn, nabycie_id=pierwotne.id)
    assert blad.value.kod == "rejestr_vat.nabycie_korekty"


def test_dowod_przed_dostawa_z_faktury_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-01-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_dowod(
            conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 1, 5), dokument="CMR 1/2026"
        )
    assert blad.value.kod == "rejestr_vat.dowod_data"


def test_dowod_z_przyszlej_daty_odmawia_w_usludze(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-01-10", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.zapisz_dowod(
            conn,
            kontekst=kontekst_testowy(),
            faktura_sprzedazy_id=faktura,
            rodzaj="WDT",
            data_otrzymania="2026-02-10",
            dokument="CMR 1/2026",
            dzisiaj=date(2026, 2, 9),
        )
    assert blad.value.kod == "rejestr_vat.dowod_przyszla_data"
    id_dowodu, _zdanie = uslugi_towary_ue.zapisz_dowod(
        conn,
        kontekst=kontekst_testowy(),
        faktura_sprzedazy_id=faktura,
        rodzaj="WDT",
        data_otrzymania="2026-02-10",
        dokument="CMR 1/2026",
        dzisiaj=date(2026, 2, 10),
    )
    assert id_dowodu > 0


def test_wycofanie_nabycia_z_korekta_odmawia_az_do_wycofania_korekty(cfg_i_baza):
    # Bez nabycia pierwotnego korekta -200 EUR weszłaby do JPK sama, więc najpierw wycofuje się korektę.
    _cfg, conn = cfg_i_baza
    pierwotne = _wnt(conn)
    korekta = nabycie.zapisz_korekte(
        conn,
        nabycie_id=pierwotne.id,
        dowod="DE-KOR/2026/1",
        data_wystawienia=date(2026, 9, 20),
        kwota=Decimal("200"),
        przyczyna_od_wystawienia=True,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.wycofaj_nabycie(
            conn, kontekst=kontekst_testowy(), nabycie_id=pierwotne.id, uzasadnienie="pomyłka"
        )
    assert blad.value.kod == "rejestr_vat.nabycie_korekty"
    for nabycie_id in (korekta.id, pierwotne.id):
        uslugi_towary_ue.wycofaj_nabycie(
            conn, kontekst=kontekst_testowy(), nabycie_id=nabycie_id, uzasadnienie="pomyłka"
        )
    assert nabycie.wiersze_okresu(conn, _OKRES) == ()


def _wywozy_faktury_w_roku(conn, rok: int, faktura_id: int) -> list[tuple[str, dict[str, Decimal]]]:
    """Okresy roku, w których `wywoz_do_okresu` (JPK i VAT-UE) wykazuje dostawę faktury, z kwotami K."""
    wynik: list[tuple[str, dict[str, Decimal]]] = []
    for miesiac in range(1, 13):
        okres = f"{rok}-{miesiac:02d}"
        wiersze, _odmowy = nabycie.wywoz_do_okresu(conn, okres)
        wynik.extend((okres, kwoty) for w, kwoty in wiersze if w["faktura_sprzedazy_id"] == faktura_id)
    return wynik


def test_wdt_ze_stycznia_bez_dowodu_kwartalny_wchodzi_raz_w_czerwcu(cfg_i_baza_bez_profilu):
    # SA2: metoda (miesiąc albo kwartał) z okresu obowiązku dostawy, nie z okresu, w którym sprawdza się JPK. WDT
    # 20 000 zł z 15.01.2027 bez dowodu, stawka krajowa 23 %. Styczeń jest w kwartale I 2027 (profil kwartalny do
    # 31.03.2027), więc 0 % wypada w deklaracji za I kwartał, a bez dowodu stawka krajowa idzie w następnym kwartale:
    # za czerwiec 2027 (art. 42 ust. 12 pkt 2). Od 1.04.2027 metoda to miesiąc, która nie może tej dostawy wpisać
    # drugi raz. Kwoty: 23 % z 20 000 zł = 4 600 zł (liczone ręcznie).
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(
        conn, czestotliwosc_jpk="kwartalna", obowiazuje_od=date(2027, 1, 1), obowiazuje_do=date(2027, 3, 31)
    )
    oznacz_profil_vat(conn, czestotliwosc_jpk="miesieczna", obowiazuje_od=date(2027, 4, 1))
    faktura = _faktura(conn, 1, data="2027-01-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "20000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    assert _wywozy_faktury_w_roku(conn, 2027, faktura) == [
        ("2027-06", {"k_19": Decimal("20000.00"), "k_20": Decimal("4600.00")})
    ]


def test_wdt_ze_stycznia_bez_dowodu_miesieczny_wchodzi_raz_w_marcu(cfg_i_baza_bez_profilu):
    # SA2, druga strona: ta sama dostawa, styczeń 2027 w profilu miesięcznym (do 31.03.2027), kwartalny od 1.04.2027.
    # Miesięczna metoda z okresu obowiązku wykazuje stawkę krajową za marzec (styczeń + 2 miesiące). Kwartalna metoda
    # od kwietnia nie może wpisać jej drugi raz w czerwcu. Kwoty jak wyżej: 4 600 zł.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(
        conn, czestotliwosc_jpk="miesieczna", obowiazuje_od=date(2027, 1, 1), obowiazuje_do=date(2027, 3, 31)
    )
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna", obowiazuje_od=date(2027, 4, 1))
    faktura = _faktura(conn, 1, data="2027-01-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "20000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    assert _wywozy_faktury_w_roku(conn, 2027, faktura) == [
        ("2027-03", {"k_19": Decimal("20000.00"), "k_20": Decimal("4600.00")})
    ]


def test_wdt_bez_metody_za_miesiac_obowiazku_odmawia_z_numerem_dokumentu(cfg_i_baza_bez_profilu):
    # WDT 20 000 zł z 15.01.2027 bez dowodu. Kartoteka VAT zaczyna się dopiero 1.02.2027, więc metody za styczeń program
    # nie zna i nie może jej zgadnąć. Stawka krajowa wypada w marcu 2027 przy metodzie miesięcznej (styczeń + 2 miesiące),
    # a w czerwcu przy kwartalnej (koniec I kwartału + 3 miesiące), więc marzec jest możliwy i plik za marzec odmawia
    # z numerem dokumentu. Za maj żadna metoda dostawy nie wpisuje, więc odmowy nie ma.
    _cfg, conn = cfg_i_baza_bez_profilu
    oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna", obowiazuje_od=date(2027, 2, 1))
    faktura = _faktura(conn, 1, data="2027-01-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "20000.00"),))
    dowod = conn.execute(
        "SELECT dowod_sprzedazy FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura,)
    ).fetchone()[0]

    wiersze, odmowy = nabycie.wywoz_do_okresu(conn, "2027-03")

    assert wiersze == ()
    assert len(odmowy) == 1
    assert dowod in odmowy[0]
    assert "2027-01" in odmowy[0]
    assert nabycie.wywoz_do_okresu(conn, "2027-05") == ((), ())


def _dziennik_nabycia(conn, operacja: str) -> list[tuple[dict | None, dict | None]]:
    """Wpisy dziennika jednej operacji, od najstarszego: (dane_przed, dane_po) jako słowniki."""
    return [
        (None if przed is None else json.loads(przed), None if po is None else json.loads(po))
        for przed, po in conn.execute(
            "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", (operacja,)
        ).fetchall()
    ]


def test_import_srodek_trwaly_idzie_do_k40_k41(cfg_i_baza):
    # Import 50 000 zł (podstawa z dokumentu celnego, bez kursu), 23 % = 11 500 zł VAT (liczone ręcznie).
    # Towar środkiem trwałym: netto do K_40, VAT do K_41; K_42 i K_43 puste.
    _cfg, conn = cfg_i_baza
    nabycie.zapisz_import(
        conn,
        dowod="PL-ZC/2026/9",
        nazwa_dostawcy="Import Co",
        data_dopuszczenia=date(2026, 9, 10),
        kwota=Decimal("50000"),
        stawka_vat="23",
        prawo_do_odliczenia="pelne",
        srodek_trwaly=True,
    )
    dane = jpk_dane.zbierz(conn, _OKRES)
    assert (dane.k_40, dane.k_41) == (Decimal("50000.00"), Decimal("11500.00"))
    assert (dane.k_42, dane.k_43) == (Decimal("0"), Decimal("0"))


def test_nabycie_bez_wyboru_srodka_jpk_odmawia_z_kodem(cfg_i_baza):
    # Wiersz sprzed migracji 0321 ma srodek_trwaly NULL: program nie zgaduje K_40/K_41 czy K_42/K_43, odmawia JPK.
    _cfg, conn = cfg_i_baza
    _wnt(conn)
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET srodek_trwaly = NULL")
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, _OKRES)
    assert blad.value.kod == "rejestr_vat.nabycie_bez_srodka"


def test_usluga_wnt_bez_wyboru_srodka_odmawia_przed_zapisem(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.zapisz_wnt(
            conn,
            kontekst=kontekst_testowy(),
            dowod="DE-FV/2026/79",
            nazwa_dostawcy="Muster GmbH",
            kraj_dostawcy="DE",
            nr_vat_dostawcy="DE123456789",
            data_dostawy="2026-09-10",
            data_wystawienia="2026-09-10",
            waluta="EUR",
            kwota="1000",
            stawka_vat="23",
            odliczenie="pelne",
            kurs="4.30",
            tabela_nbp="173/A/NBP/2026",
            srodek_trwaly=None,
        )
    assert blad.value.kod == "rejestr_vat.nabycie_srodek"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def test_wnt_zostawia_wpis_dziennika_z_kwota_i_vat(cfg_i_baza):
    _cfg, conn = cfg_i_baza

    # 1000 EUR x 4,30 = 4300,00 zł netto; 23 % = 989,00 zł VAT (liczone ręcznie).
    uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst_testowy(),
        dowod="DE-FV/2026/77",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2026-09-10",
        data_wystawienia="2026-09-10",
        waluta="EUR",
        kwota="1000",
        stawka_vat="23",
        srodek_trwaly="nie",
        odliczenie="pelne",
        kurs="4.30",
        tabela_nbp="173/A/NBP/2026",
    )

    wpisy = _dziennik_nabycia(conn, "rejestr_vat_nabycie_zapisane")
    assert len(wpisy) == 1
    przed, po = wpisy[0]
    assert przed is None
    assert po["rodzaj"] == "WNT"
    assert Decimal(po["netto_pln"]) == Decimal("4300.00")
    assert Decimal(po["podatek_pln"]) == Decimal("989.00")


def test_zmiana_odliczenia_zapisuje_wartosc_przed_i_po(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    wynik = uslugi_towary_ue.zapisz_wnt(
        conn,
        kontekst=kontekst_testowy(),
        dowod="DE-FV/2026/78",
        nazwa_dostawcy="Muster GmbH",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="DE123456789",
        data_dostawy="2026-09-10",
        data_wystawienia="2026-09-10",
        waluta="EUR",
        kwota="1000",
        stawka_vat="23",
        srodek_trwaly="nie",
        odliczenie="brak",
        kurs="4.30",
        tabela_nbp="173/A/NBP/2026",
    )

    uslugi_towary_ue.ustaw_odliczenie(
        conn, kontekst=kontekst_testowy(), nabycie_id=wynik.id, odliczenie="pelne", srodek_trwaly="nie"
    )

    wpisy = _dziennik_nabycia(conn, "rejestr_vat_nabycie_odliczenie")
    assert len(wpisy) == 1
    przed, po = wpisy[0]
    assert przed["prawo_do_odliczenia"] == "brak"
    assert przed["vat_do_odliczenia_pln"] is None
    assert po["prawo_do_odliczenia"] == "pelne"
    assert Decimal(po["vat_do_odliczenia_pln"]) == Decimal("989.00")


def test_stawka_krajowa_nadpisana_zostawia_poprzednia_wartosc(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")

    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="5", cena="netto")

    wpisy = _dziennik_nabycia(conn, "rejestr_vat_stawka_krajowa")
    assert len(wpisy) == 2
    assert wpisy[0][0] is None
    assert wpisy[0][1]["stawka_vat"] == "23"
    assert wpisy[1][0]["stawka_vat"] == "23"
    assert wpisy[1][1]["stawka_vat"] == "5"


def test_dowod_wywozu_zapisuje_wpis_dziennika(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))

    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 26), dokument="CMR 17/2026"
    )

    wpisy = _dziennik_nabycia(conn, "rejestr_vat_dowod_zapisany")
    assert len(wpisy) == 1
    assert wpisy[0][1] == {
        "faktura_sprzedazy_id": faktura,
        "rodzaj": "WDT",
        "data_otrzymania": "2026-10-26",
        "dokument": "CMR 17/2026",
    }


def test_wdt_dwie_stawki_krajowe_na_jednej_fakturze_bez_dowodu(cfg_i_baza):
    # WDT bez dowodu: pozycja 1 000 zł po stawce 5 % (książki) i pozycja 1 000 zł po 23 % (gadżety). Każda pozycja
    # niesie swoją stawkę, nie jedną na całą fakturę: 1 000 x 5 % = 50,00 zł, 1 000 x 23 % = 230,00 zł (art. 41 ust. 7a
    # ustawy o VAT). Podstawy 1 000 zł i 1 000 zł (K_15 i K_19), podatki 50,00 zł i 230,00 zł (K_16 i K_20).
    _cfg, conn = cfg_i_baza
    faktura = _faktura(
        conn,
        5,
        data="2026-09-15",
        nabywca_nip="123456789",
        kod="DE",
        pozycje=(("0 WDT", "1000.00"), ("0 WDT", "1000.00")),
    )
    poz = _pozycje_id(conn, faktura)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawki_pozycji={poz[0]: "5", poz[1]: "23"}, cena="netto")
    dane = jpk_dane.zbierz(conn, "2026-11")
    assert (dane.k_15, dane.k_16) == (Decimal("1000.00"), Decimal("50.00"))
    assert (dane.k_19, dane.k_20) == (Decimal("1000.00"), Decimal("230.00"))
    assert dane.odmowy_pozycji == ()


def test_wycofany_wnt_znika_z_vat_ue_i_zostaje_w_rejestrze_ze_sladem(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    wynik = _wnt(conn)
    assert len(vat_dane.zbierz(conn, _OKRES).pozycje) == 1

    komunikat = uslugi_towary_ue.wycofaj_nabycie(
        conn,
        kontekst=kontekst_testowy(),
        nabycie_id=wynik.id,
        uzasadnienie="zła kwota: 10000 EUR zamiast 1000 EUR",
    )

    assert komunikat == f"Wycofano nabycie id={wynik.id} za {_OKRES}."
    assert vat_dane.zbierz(conn, _OKRES).pozycje == {}
    assert nabycie.wiersze_okresu(conn, _OKRES) == ()
    wiersz = conn.execute(
        "SELECT wycofane_dnia, wycofane_uzasadnienie, netto_pln FROM rejestr_vat_nabycie_towarow WHERE id = ?",
        (wynik.id,),
    ).fetchone()
    assert tuple(wiersz) == (date.today().isoformat(), "zła kwota: 10000 EUR zamiast 1000 EUR", "4300.00")
    # 1000 EUR x 4,30 = 4300,00 zł; VAT 23 % = 989,00 zł: ślad w dzienniku niesie to, co wiersz wnosił.
    wpisy = _dziennik_nabycia(conn, "rejestr_vat_nabycie_wycofane")
    assert len(wpisy) == 1
    przed, po = wpisy[0]
    assert Decimal(przed["podatek_pln"]) == Decimal("989.00")
    assert po == {"wycofane_dnia": date.today().isoformat(), "uzasadnienie": "zła kwota: 10000 EUR zamiast 1000 EUR"}

    # Wycofany wpis nie ustawia odliczenia, nie usuwa się i nie wycofuje się drugi raz.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.ustaw_odliczenie(
            conn, kontekst=kontekst_testowy(), nabycie_id=wynik.id, odliczenie="pelne"
        )
    assert blad.value.kod == "rejestr_vat.wycofane_juz"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=wynik.id)
    assert blad.value.kod == "rejestr_vat.wycofane_juz"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.wycofaj_nabycie(
            conn, kontekst=kontekst_testowy(), nabycie_id=wynik.id, uzasadnienie="ponownie"
        )
    assert blad.value.kod == "rejestr_vat.wycofane_juz"
    assert len(_dziennik_nabycia(conn, "rejestr_vat_nabycie_wycofane")) == 1


def test_wycofanie_bez_uzasadnienia_odmawia_bez_zmian(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    wynik = _wnt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.wycofaj_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=wynik.id, uzasadnienie="   ")
    assert blad.value.kod == "rejestr_vat.wycofanie_uzasadnienie"
    assert len(vat_dane.zbierz(conn, _OKRES).pozycje) == 1
    assert conn.execute("SELECT wycofane_dnia FROM rejestr_vat_nabycie_towarow").fetchone()[0] is None


def test_po_wycofaniu_ten_sam_dokument_wchodzi_ponownie_a_aktywny_duplikat_odmawia(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    pierwszy = _wnt(conn)
    uslugi_towary_ue.wycofaj_nabycie(
        conn, kontekst=kontekst_testowy(), nabycie_id=pierwszy.id, uzasadnienie="pomyłka w dacie"
    )

    ponowny = _wnt(conn)

    assert ponowny.id != pierwszy.id
    assert [w.id for w in nabycie.wiersze_okresu(conn, _OKRES)] == [ponowny.id]
    with pytest.raises(NieprawidloweDaneError) as blad:
        _wnt(conn)
    assert blad.value.kod == "rejestr_vat.nabycie_duplikat"


def test_dowod_z_data_otrzymania_z_przyszlosci_odmawia_a_dzisiejsza_przechodzi(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))

    with pytest.raises(NieprawidloweDaneError) as blad:
        nabycie.zapisz_dowod(
            conn,
            faktura_sprzedazy_id=faktura,
            rodzaj="WDT",
            data_otrzymania=date.today() + timedelta(days=1),
            dokument="CMR 1/2026",
        )
    assert blad.value.kod == "rejestr_vat.dowod_przyszla_data"
    assert conn.execute("SELECT COUNT(*) FROM dowod_wdt_eksportu").fetchone()[0] == 0

    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date.today(), dokument="CMR 1/2026"
    )
    assert conn.execute("SELECT COUNT(*) FROM dowod_wdt_eksportu").fetchone()[0] == 1


def test_wycofany_dowod_wraca_do_brakow_a_nowy_dowod_zamyka_brak(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 17/2026"
    )
    brak_dowodu = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "brak_dowodu"]
    assert brak_dowodu == []

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczył innej faktury"
    )

    assert komunikat.startswith(f"Wycofano dowód WDT faktury id={faktura}.")
    brak_dowodu = [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "brak_dowodu"]
    # Termin deklaracji za wrzesień: 26.10.2026 (jak w teście brakującego dowodu wyżej).
    assert [p.termin for p in brak_dowodu] == [date(2026, 10, 26)]
    wpisy = _dziennik_nabycia(conn, "rejestr_vat_dowod_wycofany")
    assert len(wpisy) == 1
    assert wpisy[0][1]["uzasadnienie"] == "CMR dotyczył innej faktury"

    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 21), dokument="CMR 18/2026"
    )
    assert [p for p in nabycie.brakujace_wywozu(conn, date(2026, 10, 1)) if p.rodzaj_pozycji == "brak_dowodu"] == []
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.wycofaj_dowod(conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=999, uzasadnienie="x")
    assert blad.value.kod == "rejestr_vat.dowod_brak"


def test_opis_dowodu_do_wycofania_podaje_walute_faktury(cfg_i_baza):
    # WDT 1000 w walucie faktury EUR: opis przed wycofaniem pokazuje netto z walutą, a nie samą liczbę.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 1, data="2026-09-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE id = ?", (faktura,))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 26), dokument="CMR 17/2026"
    )
    opis = nabycie.opis_dowodu_do_potwierdzenia(conn, faktura_sprzedazy_id=faktura)
    assert opis.endswith("netto 1000.00 EUR")


def test_opis_dowodu_na_korekcie_podaje_netto_po_korekcie(cfg_i_baza):
    # WDT 1000,00 zł z 15.09.2026 skorygowany na 900,00 zł (wiersz przed 1000,00 i wiersz po 900,00). Dowód stoi na korekcie,
    # więc okno pyta o netto po korekcie: 900,00 zł. Suma przed i po to 1900,00 zł, czyli wartość, której nie ma w fakturze.
    _cfg, conn = cfg_i_baza
    korzen = _wdt_wrzesien(conn)
    korekta = _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "900.00"),), typ=2,
    )
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=korekta, rodzaj="WDT", data_otrzymania=date(2026, 10, 26), dokument="CMR 17/2026"
    )
    opis = nabycie.opis_dowodu_do_potwierdzenia(conn, faktura_sprzedazy_id=korekta)
    assert opis.endswith("netto 900.00 PLN")


def test_korekta_wdt_bez_dowodu_zmniejszajaca_mowi_o_zmniejszeniu(cfg_i_baza):
    # WDT 1000,00 zł z 15.09.2026 bez dowodu, skorygowany na 900,00 zł: korekta k_21 = 900,00 - 1000,00 = -100,00 zł w tym
    # samym wrześniu. Bez dowodu w terminie zmniejszenie idzie ze stawką krajową, a VAT-UE ma napisać to słowo, nie „zwiększenie”.
    _cfg, conn = cfg_i_baza
    korzen = _wdt_wrzesien(conn)
    _korekta_pary(
        conn, 2, data="2026-09-20", korygowana=korzen,
        zmiany=((_pierwsza_pozycja(conn, korzen), "0 WDT", "900.00"),), typ=2,
    )

    korekty = [t for t in vat_dane.zbierz(conn, _OKRES).wykluczone if t.startswith("Korekta ")]
    assert len(korekty) == 1
    assert "(-100.00 zł)" in korekty[0]
    assert "więc zmniejszenie idzie ze stawką krajową" in korekty[0]
    assert "zwiększenie" not in korekty[0]


def test_wycofanie_dowodu_po_zlozeniu_jpk_mowi_o_korekcie(cfg_i_baza):
    # WDT 1000 z 15.09.2026, dowod 20.10.2026 przed terminem za wrzesien (26.10): 0 % w JPK za wrzesien.
    # JPK za wrzesien zlozony z 0 %. Wycofanie dowodu zmienia ten plik, wiec komunikat ma to powiedziec.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    # Miesięczny JPK_V7M odnotowany ręcznie ma kanał 'inny' (CHECK z migracji 0081 i zlozenia.model.KANALY);
    # 'jpk_v7m' istnieje tylko w widoku wysyłek programu. Rodzaj zapisany jak w widoku: 'JPK_V7M'.
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "Za 2026-09 złożono już VAT-UE albo JPK" in komunikat
    assert komunikat.endswith("program jej nie wysyła.")


def test_zapis_dowodu_po_zlozeniu_jpk_mowi_o_korekcie(cfg_i_baza):
    # WDT 1000 z 15.09.2026 bez dowodu. Dowód z 20.10.2026 przed terminem za wrzesien (26.10) daje 0 % w 09/2026,
    # a JPK za 09/2026 jest już złożony ręcznie. Zapis dowodu zmienia więc złożony plik i zdanie ma to powiedzieć.
    # Zapis zwraca parę (id, zdanie); przed zmianą zwracał samo id, więc rozpakowanie pada na starym kodzie.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    id_dowodu, zdanie = uslugi_towary_ue.zapisz_dowod(
        conn,
        kontekst=kontekst_testowy(),
        faktura_sprzedazy_id=faktura,
        rodzaj="WDT",
        data_otrzymania="2026-10-20",
        dokument="CMR 1/2026",
        dzisiaj=date(2026, 10, 20),
    )

    assert id_dowodu > 0
    assert zdanie is not None
    assert "Za 2026-09 złożono już VAT-UE albo JPK" in zdanie
    assert zdanie.endswith("program jej nie wysyła.")


def test_wycofanie_dowodu_po_wysylce_bez_wyniku_mowi_o_korekcie(cfg_i_baza):
    # Ten sam WDT z dowodem 20.10.2026 (0 % w 09/2026). Wysyłka JPK za 09/2026 na bramkę produkcyjną bez wyniku
    # (próba bez zakończenia, bez UPO) też zamyka okres, bo urząd mógł już dostać plik. Wycofanie dowodu ma to powiedzieć.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-09', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) VALUES ('2026-09', 'prod', 'dane_autoryzujace')"
    )
    conn.commit()

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "Za 2026-09 złożono już VAT-UE albo JPK" in komunikat
    assert "wysłano JPK bez wyniku" in komunikat
    assert komunikat.endswith("program jej nie wysyła.")


def _zakoncz_wysylke_jpk_v7m(conn, okres: str, status: str) -> None:
    """Wysyłka JPK_V7M na bramkę produkcyjną zamknięta wynikiem bramki, tak jak zapisuje ją `uslugi.jpk`: próba
    z `zakonczono_ts` i wiersz `jpk_v7m_wysylka` z numerem referencyjnym. Status `wyslane` znaczy plik wysłany bez UPO."""
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')",
        (okres,),
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, zakonczono_ts, wynik, numer_referencyjny) "
        "VALUES (?, 'prod', 'dane_autoryzujace', '2026-10-25T10:00:00.000Z', ?, 'REF-0926')",
        (okres, status),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, numer_referencyjny) "
        "VALUES (?, 'dane_autoryzujace', 'prod', ?, 'REF-0926')",
        (okres, status),
    )
    conn.commit()


def test_wycofanie_dowodu_po_wysylce_bez_upo_mowi_o_korekcie(cfg_i_baza):
    # Wysyłka JPK za 09/2026 zamknięta z numerem referencyjnym, bez UPO: urząd mógł przyjąć plik, więc to
    # „wysłany bez wyniku” i zdanie o korekcie ma się pojawić. Przed poprawką `_zlozono` liczyło tylko otwartą
    # próbę i przyjęte złożenia, więc zamknięta wysyłka bez UPO znikała i wycofanie dowodu milczało.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    _zakoncz_wysylke_jpk_v7m(conn, "2026-09", "wyslane")

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "Za 2026-09 złożono już VAT-UE albo JPK" in komunikat
    assert komunikat.endswith("program jej nie wysyła.")


def test_zapis_dowodu_wdt_po_terminie_wymienia_wrzesien_i_listopad_ze_stawka_krajowa(cfg_i_baza):
    # WDT 1000 z 15.09.2026 bez dowodu: od terminu za wrzesień (26.10.2026) i za listopad wykazany ze stawką krajową 23 %,
    # czyli K_19 1000 i K_20 230 w 11/2026. JPK za 09 i za 11 są złożone. Dowód 10.01.2027 przyszedł po terminie za wrzesień, więc
    # wrzesień dostaje 0 % korektą (art. 42 ust. 12a), a listopad traci stawkę krajową. Oba pliki trzeba skorygować ręcznie.
    # Przed poprawką zdanie wymieniało tylko wrzesień, bo listopad był po stronie „przed” i nie pojawiał się w „po”.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    dane_przed = jpk_dane.zbierz(conn, "2026-11")
    assert (dane_przed.k_19, dane_przed.k_20) == (Decimal("1000.00"), Decimal("230.00"))
    _zloz_jpk_v7m_recznie(conn, "2026-09", "2026-10-20")
    _zloz_jpk_v7m_recznie(conn, "2026-11", "2026-12-20")

    _id_dowodu, zdanie = uslugi_towary_ue.zapisz_dowod(
        conn,
        kontekst=kontekst_testowy(),
        faktura_sprzedazy_id=faktura,
        rodzaj="WDT",
        data_otrzymania="2027-01-10",
        dokument="CMR 2/2027",
        dzisiaj=date(2027, 1, 10),
    )

    assert zdanie is not None
    assert "Za 2026-09 złożono już VAT-UE albo JPK" in zdanie
    assert "Za 2026-11 złożono już VAT-UE albo JPK" in zdanie


def test_zapis_dowodu_eksport_po_terminie_wskazuje_okres_korekty_a_nie_zlozony_okres_wysylki(cfg_i_baza):
    # Eksport 2000 zł z 15.09.2026 idzie ze stawką krajową do 10/2026 (460 zł). JPK za 10/2026 i za 12/2026 są złożone.
    # Dowód 1.12.2026 przyszedł po terminie, więc JPK za 10/2026 się nie zmienia, a korekta na 0 % wraca do 12/2026.
    # Zdanie ma wskazać 12/2026 i nie może wskazywać 10/2026, bo tam nic się nie zmienia. Przed poprawką porównanie
    # z pustym stanem przed pierwszym dowodem zaliczało 10/2026 jako zmienione.
    _cfg, conn = cfg_i_baza
    faktura = _faktura(conn, 3, data="2026-09-15", nabywca_nip="123456789", kod="US", pozycje=(("0 EX", "2000.00"),))
    nabycie.zapisz_stawke_krajowa(conn, faktura_sprzedazy_id=faktura, stawka_vat="23", cena="netto")
    _zloz_jpk_v7m_recznie(conn, "2026-10", "2026-11-20")
    _zloz_jpk_v7m_recznie(conn, "2026-12", "2027-01-20")

    id_dowodu, zdanie = uslugi_towary_ue.zapisz_dowod(
        conn,
        kontekst=kontekst_testowy(),
        faktura_sprzedazy_id=faktura,
        rodzaj="EKS",
        data_otrzymania="2026-12-01",
        dokument="MRN 26PL1",
        dzisiaj=date(2026, 12, 1),
    )

    assert id_dowodu > 0
    assert zdanie is not None
    assert "Za 2026-12 złożono już VAT-UE albo JPK" in zdanie
    assert "2026-10" not in zdanie


def test_wycofanie_dowodu_nie_mowi_o_otwartej_v7k_za_inny_kwartal(cfg_i_baza):
    # Otwarta wysyłka JPK_V7K za marzec 2027 niesie kwartał I 2027, a nie wrzesień ani listopad 2026. Zmiana dowodu za
    # wrzesień i listopad nie rusza jej pliku, więc komunikat nie może ich wymieniać. Przed poprawką warunek brał każdy późniejszy kwartał.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2027-03', 1, 'JPK_V7K_2027-03.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji) VALUES ('2027-03', 'prod', 'dane_autoryzujace')"
    )
    conn.commit()

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "Za 2026-09 złożono" not in komunikat
    assert "wysłano JPK bez wyniku" not in komunikat


def test_zapis_dowodu_po_wysylce_odrzuconej_nie_mowi_o_korekcie(cfg_i_baza):
    # Odrzucony plik nie jest w urzędzie, więc dowód z 20.10 nie zmienia złożonego pliku: zdania o korekcie nie ma.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    _zakoncz_wysylke_jpk_v7m(conn, "2026-09", "odrzucone")

    id_dowodu, zdanie = uslugi_towary_ue.zapisz_dowod(
        conn,
        kontekst=kontekst_testowy(),
        faktura_sprzedazy_id=faktura,
        rodzaj="WDT",
        data_otrzymania="2026-10-20",
        dokument="CMR 1/2026",
        dzisiaj=date(2026, 10, 20),
    )

    assert id_dowodu > 0
    assert zdanie is None


def test_wycofanie_dowodu_bez_zlozenia_nie_mowi_o_korekcie_i_opisuje_brak(cfg_i_baza):
    # Ten sam WDT bez zlozonego pliku: brak ostrzezenia o korekcie. Komunikat mowi, co program naprawde robi:
    # brak dowodu pokazuje tylko do terminu, a nie az do konca.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "złożono" not in komunikat
    assert "pokazuje tylko do terminu" in komunikat
    assert "wskaże brak w rejestrze" not in komunikat


def test_wycofanie_dowodu_mowi_o_korekcie_takze_za_okres_z_23_procent(cfg_i_baza):
    # WDT 1000 z 15.09.2026, dowód 20.10.2026 przed terminem za wrzesień (26.10): 0 % w 09/2026. Po wycofaniu
    # dostawa wraca ze stawką krajową do 11/2026 (art. 42 ust. 12 pkt 2 ustawy o VAT). Złożony JPK za 11/2026
    # niesie ją z 23 %, więc komunikat ma wskazać ten okres. Za 09/2026 nic nie złożono.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-11', '2026-12-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "Za 2026-11 złożono już VAT-UE albo JPK" in komunikat
    assert "Za 2026-09 złożono" not in komunikat


def test_wycofanie_dowodu_po_zlozeniu_v7k_mowi_o_korekcie(cfg_i_baza):
    # WDT jak wyżej, dowód 20.10.2026: 0 % w 09/2026. JPK_V7K za wrzesień 2026 (miesiąc 3 kwartału) obejmuje
    # wrzesień, więc zmiana dotrze do pliku dopiero korektą i komunikat ma to powiedzieć.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_wrzesien(conn)
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2026, 10, 20), dokument="CMR 1/2026"
    )
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPKV7K', '2026-09', '2026-10-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    komunikat = uslugi_towary_ue.wycofaj_dowod(
        conn, kontekst=kontekst_testowy(), faktura_sprzedazy_id=faktura, uzasadnienie="CMR dotyczy innej faktury"
    )

    assert "Za 2026-09 złożono już VAT-UE albo JPK" in komunikat
    assert komunikat.endswith("program jej nie wysyła.")


def test_wycofanie_nabycia_po_zlozeniu_v7k_mowi_o_korekcie(cfg_i_baza):
    # WNT z 10.09.2026 (okres 09/2026) objęty JPK_V7K za wrzesień 2026: wycofanie zostawia wpis ze śladem,
    # a zmiana w pliku idzie korektą, co komunikat ma powiedzieć.
    _cfg, conn = cfg_i_baza
    pierwszy = _wnt(conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPKV7K', '2026-09', '2026-10-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    komunikat = uslugi_towary_ue.wycofaj_nabycie(
        conn, kontekst=kontekst_testowy(), nabycie_id=pierwszy.id, uzasadnienie="pomyłka w kwocie"
    )

    assert "Złożone albo wysłane bez wyniku: JPK za 2026-09. Wpis zniknie z tych plików dopiero korektą" in komunikat


def test_usuniecie_nabycia_odmawia_gdy_v7k_za_kwartal_zlozony(cfg_i_baza):
    _cfg, conn = cfg_i_baza
    pierwszy = _wnt(conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('jpk_v7k', 'JPKV7K', '2026-09', '2026-10-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_towary_ue.usun_nabycie(conn, kontekst=kontekst_testowy(), nabycie_id=pierwszy.id)
    assert blad.value.kod == "rejestr_vat.nabycie_po_zlozeniu"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


def _zloz_vat_ue_recznie(conn, okres: str, zlozono: str) -> None:
    """VAT-UE za `okres` odnotowana ręcznie: złożenie, z którym powiązana jest informacja (jak po wysyłce programu)."""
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


def _zloz_jpk_v7m_recznie(conn, okres: str, zlozono: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie')",
        (okres, zlozono),
    )
    conn.commit()


def _korekty_wdt_w_skrzynce(conn, faktura: int, dzisiaj: date) -> list:
    return [
        p
        for p in uslugi_skrzynka._pozycje_wywozu(conn, dzisiaj)
        if p.identyfikator == f"wywoz:{faktura}:korekta"
    ]


def _wdt_marzec_dowod_po_terminie(conn) -> int:
    """WDT 1000 zł z 15.03.2027 (okres 2027-03). Dowód 27.04.2027 przyszedł po terminie marca (26.04.2027), więc JPK za
    marzec wykazuje dostawę 0 % korektą (art. 42 ust. 12a) i VAT-UE za marzec też. Dowód wpisany do dziennika 27.04."""
    faktura = _faktura(conn, 2, data="2027-03-15", nabywca_nip="123456789", kod="DE", pozycje=(("0 WDT", "1000.00"),))
    nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="WDT", data_otrzymania=date(2027, 4, 27),
        dokument="CMR 3/2027", dzisiaj=date(2027, 4, 27),
    )
    return faktura


def test_korekta_wdt_zostaje_po_zlozeniu_sprzed_wpisu_dowodu(cfg_i_baza):
    # Złożenia z 10.01.2000 są przed każdym wpisem dowodu (wpis to dziś), więc korekta w skrzynce zostaje.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_marzec_dowod_po_terminie(conn)
    _zloz_jpk_v7m_recznie(conn, "2027-03", "2000-01-10")
    _zloz_vat_ue_recznie(conn, "2027-03", "2000-01-10")

    assert len(_korekty_wdt_w_skrzynce(conn, faktura, date(2027, 4, 28))) == 1


def test_korekta_wdt_znika_dopiero_po_jpk_i_vat_ue_zlozonych_po_wpisie_dowodu(cfg_i_baza):
    # Złożenia z datą 2099 są po każdym wpisie dowodu (wpis to dziś), więc liczą się jako późniejsze.
    # Sam JPK za marzec nie wystarcza: korekta WDT za miesiąc powstania obowiązku wymaga też VAT-UE.
    _cfg, conn = cfg_i_baza
    faktura = _wdt_marzec_dowod_po_terminie(conn)
    dzisiaj = date(2027, 4, 28)
    _zloz_jpk_v7m_recznie(conn, "2027-03", "2099-06-10")
    assert len(_korekty_wdt_w_skrzynce(conn, faktura, dzisiaj)) == 1

    _zloz_vat_ue_recznie(conn, "2027-03", "2099-06-10")

    assert _korekty_wdt_w_skrzynce(conn, faktura, dzisiaj) == []


def test_zapis_progu_nabycia_nie_liczy_noty_z_pozniejszego_roku(cfg_i_baza):
    """WNT 100 000 zł netto i 23 000 zł VAT z 2026, proporcja 50 %, środek trwały. Nota z 15.03.2028 zbija netto do
    10 000 zł i podatek do 2 300 zł. Zapis oddania za 2026 liczy próg z notami do końca 2026: wartość 100 000 + 23 000
    zł = 123 000 zł, więc środek jest duży i rodzaj `nieruchomosc=False` jest dozwolony. Przed poprawką próg liczył notę
    z 2028 (10 000 + 2 300 = 12 300 zł ≤ 15 000 zł), środek był mały i zapis odmawiał `korekty.nieruchomosc_zbedna`."""
    _cfg, conn = cfg_i_baza
    wynik = _wnt_pln(conn, odliczenie="czesciowe", proporcja=Decimal("0.5"), srodek_trwaly=True)
    nabycie.zapisz_korekte(
        conn,
        nabycie_id=wynik.id,
        dowod="DE-KOR/2028/PROG",
        data_wystawienia=date(2028, 3, 15),
        kwota=Decimal("90000"),
        przyczyna_od_wystawienia=False,
        data_przyczyny=date(2028, 3, 15),
        dzisiaj=date(2028, 3, 15),
    )

    korekty_vat.zapisz_dane_srodka_nabycia(
        conn, nabycie_id=wynik.id, rok_oddania=2026, miesiac_oddania=None, nieruchomosc=False, kontekst=kontekst_testowy()
    )

    rodzaj = conn.execute(
        "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_nabycia WHERE nabycie_id = ?", (wynik.id,)
    ).fetchone()
    assert (rodzaj[0], rodzaj[1]) == (2026, 0)
