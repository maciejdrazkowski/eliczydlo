"""Faktura zagranicznego usługodawcy spoza KSeF (import usług): koszt w KPiR
w złotych, VAT po obu stronach rejestru, JPK_V7M (K_27/K_28 albo K_29/K_30
plus K_42/K_43), zaliczka PIT i korekta JPK.

Dane to faktury z folderu kosztów (Dostawca Alfa Ireland, Dostawca Beta) z kursami
NBP wybranymi przez właściciela; oczekiwane kwoty policzone RĘCZNIE (kurs ×
kwota, zaokrąglenie do grosza, 23% od kwoty w złotych), nie funkcją
programu."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError
import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import zakupy_zagraniczne
from eliczydlo.uslugi import zlozenia
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat, REPO_ROOT, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"
_DOSTAWCA_A = ("Dostawca Alfa Ireland, Limited", "IE", "IE1234567FA")
_DOSTAWCA_B = ("Dostawca Beta, LLC", "US", "EU123456789")

#: Numery tabel A poza 173/A/NBP/2026 (z faktury) policzone jako kolejny dzień
#: roboczy roku od tej tabeli — dane testowe, nie odczyt z NBP.
#: (data, numer, usługodawca, waluta, netto, kurs, tabela, koszt zł, VAT importu zł)
_FAKTURY = (
    ("2026-09-08", "DA-0001", _DOSTAWCA_A, "EUR", "180.00", "4.3100", "173/A/NBP/2026", "775.80", "178.43"),
    ("2026-09-28", "DA-0002", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    ("2026-10-16", "DA-0003", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    ("2026-10-23", "DA-0004", _DOSTAWCA_A, "USD", "20.00", "3.8886", "206/A/NBP/2026", "77.77", "17.89"),
    ("2026-10-30", "DA-0005", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    ("2026-10-31", "DB-0001", _DOSTAWCA_B, "USD", "5.18", "3.9251", "212/A/NBP/2026", "20.33", "4.68"),
    ("2026-10-31", "DB-0002", _DOSTAWCA_B, "USD", "10.00", "3.9251", "212/A/NBP/2026", "39.25", "9.03"),
    ("2026-11-02", "DB-0003", _DOSTAWCA_B, "USD", "5.00", "3.9251", "212/A/NBP/2026", "19.63", "4.51"),
    ("2026-11-03", "DA-0006", _DOSTAWCA_A, "USD", "10.00", "3.9389", "213/A/NBP/2026", "39.39", "9.06"),
    ("2026-11-07", "DB-0004", _DOSTAWCA_B, "USD", "5.00", "3.9321", "217/A/NBP/2026", "19.66", "4.52"),
    ("2026-11-08", "DB-0005", _DOSTAWCA_B, "USD", "5.00", "3.9321", "217/A/NBP/2026", "19.66", "4.52"),
    ("2026-11-14", "DA-0007", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    ("2026-11-17", "DA-0008", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    ("2026-11-21", "DA-0009", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    ("2026-11-25", "DB-0006", _DOSTAWCA_B, "USD", "5.00", "4.0819", "228/A/NBP/2026", "20.41", "4.69"),
    ("2026-11-28", "DB-0007", _DOSTAWCA_B, "USD", "5.00", "4.0754", "231/A/NBP/2026", "20.38", "4.69"),
)

_KOSZTY_MIESIECY = {"2026-09": "1506.69", "2026-10": "1599.13", "2026-11": "2331.80"}


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD)


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: zakup zagraniczny")


def _dodaj(cfg, conn, faktura, **dodatkowe):
    data, numer, (nazwa, kraj, nr_vat), waluta, netto, kurs, tabela, _koszt, _vat = faktura
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=_kontekst(),
        numer_faktury=numer,
        nazwa_dostawcy=nazwa,
        kraj_dostawcy=kraj,
        nr_vat_dostawcy=nr_vat,
        data_wystawienia=data,
        data_zaplaty=data,
        waluta=waluta,
        kwota_netto=netto,
        kurs_nbp=kurs,
        tabela_nbp=tabela,
        **dodatkowe,
    )


def _dodaj_wszystkie(cfg, conn) -> None:
    for faktura in _FAKTURY:
        _dodaj(cfg, conn, faktura)


def test_zakup_zagraniczny_powyzej_progu_bez_flagi_ostrzega_w_wyniku(cfg, conn):
    """MEDIUM 4: import usług nie ma flagi środka, więc zakup powyżej 10 000 zł
    idzie w całości do kosztów. Wynik ma to powiedzieć wprost."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(
        cfg,
        conn,
        ("2026-09-08", "DA-WARN", _DOSTAWCA_A, "PLN", "12000.00", None, None, "12000.00", "0"),
    )
    assert wynik.koszt_pln == Decimal("12000.00")
    assert "Jeśli to środek trwały" in wynik.opis_kosztu


def test_zakup_zagraniczny_ponizej_progu_nie_ostrzega(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(
        cfg,
        conn,
        ("2026-09-08", "DA-SMALL", _DOSTAWCA_A, "PLN", "730.89", None, None, "730.89", "168.10"),
    )
    assert wynik.opis_kosztu == "Koszt w KPiR: 730.89 zł."


def _koszty_kpir(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    wiersze = conn.execute(
        "SELECT kol16_razem_wydatki FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
    ).fetchall()
    return sum((Decimal(w[0]) for w in wiersze), Decimal("0"))


def _jpk(conn, cfg, okres):
    return v7m.generuj(conn, cfg, okres, data_wytworzenia=datetime(2026, 12, 20, 8, 0, 0))


def _wiersze_xml(xml: bytes, element: str) -> list[dict[str, str]]:
    ns = {"j": "http://crd.gov.pl/wzor/2025/12/19/14090/"}
    korzen = etree.fromstring(xml)
    wynik = []
    for wiersz in korzen.iterfind(f".//j:{element}", ns):
        wynik.append({etree.QName(p).localname: (p.text or "") for p in wiersz})
    return wynik


def test_faktura_w_euro_po_kursie_nbp_koszt_i_vat_importu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # 180,00 EUR × 4,3100 = 775,80 zł; VAT 23% = 178,43 zł (178,434 -> grosz).
    wynik = _dodaj(cfg, conn, _FAKTURY[0])

    assert wynik.koszt_pln == Decimal("775.80")
    assert wynik.podatek_import_pln == Decimal("178.43")
    assert wynik.pola_jpk == "K_29/K_30"
    assert wynik.okres == "2026-09"
    assert _koszty_kpir(conn, "2026-09") == Decimal("775.80")
    opis = conn.execute(
        "SELECT kol8_opis FROM kpir_wpis WHERE miesiac = '2026-09' AND zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    assert "173/A/NBP/2026" in opis and "4.3100" in opis and "EUR" in opis


def test_faktura_w_dolarach_dwa_miejsca_po_kursie(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(cfg, conn, _FAKTURY[3])

    assert wynik.koszt_pln == Decimal("77.77")
    assert wynik.podatek_import_pln == Decimal("17.89")


def test_wybor_vat_do_kosztow_podnosi_koszt_do_954_23(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Polski VAT od sprzedawcy: 41,40 EUR × 4,3100 = 178,43 zł. Wliczony do
    # kosztów daje 775,80 + 178,43 = 954,23; niewliczony zostawia 775,80.
    wynik = _dodaj(cfg, conn, _FAKTURY[0], kwota_vat="41.40", vat_do_kosztow=True)

    assert wynik.koszt_pln == Decimal("954.23")
    assert _koszty_kpir(conn, "2026-09") == Decimal("954.23")
    # Import usług liczy się od netto, nie od kosztu z obcym VAT.
    assert wynik.podatek_import_pln == Decimal("178.43")


def test_vat_od_sprzedawcy_bez_decyzji_odmowa(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    with pytest.raises(NieprawidloweDaneError):
        _dodaj(cfg, conn, _FAKTURY[0], kwota_vat="41.40")

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


def test_sumy_miesiecy_z_wyboru_wlasciciela(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _dodaj_wszystkie(cfg, conn)

    for miesiac, oczekiwany in _KOSZTY_MIESIECY.items():
        assert _koszty_kpir(conn, miesiac) == Decimal(oczekiwany), miesiac
    vat_importu = {
        miesiac: sum(
            Decimal(f[8]) for f in _FAKTURY if f[0].startswith(miesiac)
        )
        for miesiac in _KOSZTY_MIESIECY
    }
    assert vat_importu == {
        "2026-09": Decimal("346.53"),
        "2026-10": Decimal("367.80"),
        "2026-11": Decimal("536.29"),
    }


def test_zaliczka_pit_za_pazdziernik_0_a_za_listopad_107(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Przychód narastająco: 07-10 3 000 zł, 07-11 6 000 zł. Koszty narastająco
    # (tylko faktury zagraniczne): 07-10 3 105,82; 07-11 5 437,62.
    # Dochód 07-10 < 0 -> zaliczka 0; dochód 07-11 562,38 × 19% = 106,85 -> 107.
    _dodaj_wszystkie(cfg, conn)
    for miesiac, kwota in (("2026-10", "3000"), ("2026-11", "3000")):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
            kraj_kontrahenta="PL",
            nip_kontrahenta="9990001122",
            nazwa_kontrahenta="Kontrahent",
            opis="Faktura",
            kwota_netto=Decimal(kwota),
            nip_pracodawcow=[],
        )

    pazdziernik = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-10")
    listopad = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-11")

    assert pazdziernik.zaliczka_biezaca == Decimal("0")
    assert listopad.zaliczka_biezaca == Decimal("107")


def test_jpk_pazdziernika_ma_import_po_obu_stronach_i_przechodzi_xsd(cfg, conn, walidator):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _dodaj_wszystkie(cfg, conn)

    wynik = _jpk(conn, cfg, "2026-10")

    assert walidator.waliduj(wynik.xml_bytes).ok is True
    sprzedaz = _wiersze_xml(wynik.xml_bytes, "SprzedazWiersz")
    zakup = _wiersze_xml(wynik.xml_bytes, "ZakupWiersz")
    assert len(sprzedaz) == 5 and len(zakup) == 5
    # Dostawca Alfa (IE, UE): K_29/K_30 z kodem kraju; Dostawca Beta (poza UE): K_27/K_28.
    dostawca_a = next(w for w in sprzedaz if w["DowodSprzedazy"] == "DA-0004")
    assert dostawca_a["KodKrajuNadaniaTIN"] == "IE"
    assert dostawca_a["NrKontrahenta"] == "1234567FA"
    assert (dostawca_a["K_29"], dostawca_a["K_30"]) == ("77.77", "17.89")
    dostawca_b = next(w for w in sprzedaz if w["DowodSprzedazy"] == "DB-0001")
    assert "KodKrajuNadaniaTIN" not in dostawca_b
    assert (dostawca_b["K_27"], dostawca_b["K_28"]) == ("20.33", "4.68")
    zakup_dostawca_a = next(w for w in zakup if w["DowodZakupu"] == "DA-0004")
    assert (zakup_dostawca_a["K_42"], zakup_dostawca_a["K_43"]) == ("77.77", "17.89")
    # Deklaracja: P_27/P_28 (Dostawca Beta) i P_29/P_30 (Dostawca Alfa) w złotych pełnych,
    # P_37/P_38 to sumy tych pól (P_37 = 60 + 1540; groszowa suma 1599,47 dałaby
    # 1599), P_42/P_43 i P_48 to naliczony po stronie zakupu.
    # Kwoty wiersza: K_29 = 77,77 + 2 × 730,89; K_30 = 17,89 + 2 × 168,10;
    # K_27 = 20,33 + 39,25; K_28 = 4,68 + 9,03.
    deklaracja_xml = _wiersze_xml(wynik.xml_bytes, "PozycjeSzczegolowe")[0]
    assert {k: deklaracja_xml[k] for k in ("P_27", "P_28", "P_29", "P_30", "P_37", "P_38")} == {
        "P_27": "60",
        "P_28": "14",
        "P_29": "1540",
        "P_30": "354",
        "P_37": "1600",
        "P_38": "368",
    }
    assert (deklaracja_xml["P_42"], deklaracja_xml["P_43"], deklaracja_xml["P_48"]) == (
        "1599",
        "368",
        "368",
    )
    # Faktura spoza KSeF nie ma numeru KSeF: znacznik BFK, nie OFF.
    assert dostawca_a["BFK"] == "1" and zakup_dostawca_a["BFK"] == "1"
    assert "OFF" not in zakup_dostawca_a


def test_p51_bez_zmian_po_imporcie_uslug(cfg, conn, walidator):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Sprzedaż krajowa 3 000 zł netto = 690 zł VAT należnego w październiku.
    # Import podnosi P_38 i P_48 o tę samą kwotę, więc P_51 zostaje 690.
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "3000.00", "690.00"),)
        ),
    )
    przed = _jpk(conn, cfg, "2026-10")
    assert przed.dane.p_51_do_zaplaty == Decimal("690")

    _dodaj_wszystkie(cfg, conn)
    po = _jpk(conn, cfg, "2026-10")

    assert walidator.waliduj(po.xml_bytes).ok is True
    assert po.dane.p_51_do_zaplaty == Decimal("690")
    # P_38 = P_20 690 + P_28 14 + P_30 354; P_48 = P_43 368 (K_43 367,80).
    assert po.dane.p_38_podatek_nalezny == Decimal("1058")
    assert po.dane.p_48_podatek_naliczony == Decimal("368")


def test_korekta_za_okres_ze_zlozeniem_przyjetym_ma_cel_zlozenia_2(cfg, conn, walidator):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _dodaj(cfg, conn, _FAKTURY[0])
    pierwotna = _jpk(conn, cfg, "2026-09")
    assert pierwotna.dane.cel_zlozenia == 1
    assert b'<CelZlozenia poz="P_7">1</CelZlozenia>' in pierwotna.xml_bytes

    zlozenia.odnotuj(
        conn,
        kontekst=_kontekst(),
        kanal="inny",
        rodzaj="JPK_V7M",
        zlozono="2026-10-25",
        status="przyjete",
        okres="2026-09",
    )
    korekta = _jpk(conn, cfg, "2026-09")

    assert korekta.dane.cel_zlozenia == 2
    assert b'<CelZlozenia poz="P_7">2</CelZlozenia>' in korekta.xml_bytes
    assert walidator.waliduj(korekta.xml_bytes).ok is True
    assert korekta.sciezka_xml.name.endswith("_korekta.xml")
    assert korekta.sciezka_xml != pierwotna.sciezka_xml


def test_ta_sama_faktura_drugi_raz_odmowa_bez_podwojenia_kosztu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _dodaj(cfg, conn, _FAKTURY[0])

    with pytest.raises(NieprawidloweDaneError, match="jest już w programie"):
        _dodaj(cfg, conn, _FAKTURY[0])

    assert _koszty_kpir(conn, "2026-09") == Decimal("775.80")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 1


def test_data_zaplaty_inna_niz_wystawienia_odmowa(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    with pytest.raises(NieprawidloweDaneError, match="Data zapłaty"):
        zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
            cfg,
            conn,
            kontekst=_kontekst(),
            numer_faktury="X1",
            nazwa_dostawcy=_DOSTAWCA_A[0],
            kraj_dostawcy="IE",
            nr_vat_dostawcy=_DOSTAWCA_A[2],
            data_wystawienia="2026-10-16",
            data_zaplaty="2026-10-20",
            waluta="PLN",
            kwota_netto="100.00",
        )

    assert _koszty_kpir(conn, "2026-10") == Decimal("0")


def test_waluta_obca_bez_kursu_odmowa_i_brak_zapisu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    faktura = _FAKTURY[0]
    with pytest.raises(NieprawidloweDaneError, match="kurs"):
        zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
            cfg,
            conn,
            kontekst=_kontekst(),
            numer_faktury=faktura[1],
            nazwa_dostawcy=faktura[2][0],
            kraj_dostawcy="IE",
            nr_vat_dostawcy=faktura[2][2],
            data_wystawienia=faktura[0],
            data_zaplaty=faktura[0],
            waluta="EUR",
            kwota_netto="180.00",
        )

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


def test_cli_zaksieguj_zakup_zagraniczny_drukuje_kwoty_i_zapisuje_koszt(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DA-0001", "--dostawca", "Dostawca Alfa Ireland, Limited",
        "--kraj", "IE", "--nr-vat", "IE1234567FA",
        "--data-wystawienia", "2026-09-08", "--data-zaplaty", "2026-09-08",
        "--waluta", "EUR", "--netto", "180,00", "--kurs", "4,3100",
        "--tabela", "173/A/NBP/2026",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 0, wydruk
    assert "koszt 775.80 zł" in wydruk
    assert "Koszt w KPiR: 775.80 zł." in wydruk
    assert "K_29/K_30" in wydruk and "178.43" in wydruk
    baza = db.polacz(sciezka_bazy)
    try:
        assert _koszty_kpir(baza, "2026-09") == Decimal("775.80")
    finally:
        baza.close()


def test_cli_zakup_zagraniczny_odmowa_zdaniem_bez_tracebacku(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DA-0001", "--dostawca", "Dostawca Alfa Ireland, Limited",
        "--kraj", "IE", "--nr-vat", "IE1234567FA",
        "--data-wystawienia", "2026-09-08", "--data-zaplaty", "2026-09-08",
        "--waluta", "EUR", "--netto", "180,00",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "kurs" in wydruk
    assert "Traceback" not in wydruk
