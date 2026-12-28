"""Faktura zagranicznego usługodawcy spoza KSeF (import usług): koszt w KPiR
w złotych, VAT po obu stronach rejestru, JPK_V7M (K_27/K_28 albo K_29/K_30
plus K_42/K_43), zaliczka PIT i korekta JPK.

Dane to faktury z folderu kosztów (Dostawca Alfa Ireland, Dostawca Beta) z kursami
NBP wybranymi przez właściciela; oczekiwane kwoty policzone RĘCZNIE (kurs ×
kwota, zaokrąglenie do grosza, 23% od kwoty w złotych), nie funkcją
programu."""

from __future__ import annotations

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import KpirError, NieprawidloweDaneError, VatJpkError
import dataclasses
import shlex
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import pkpir as jpk_pkpir
from eliczydlo.jpk import v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import teka as uslugi_teka
from eliczydlo.uslugi import zakupy_zagraniczne
from eliczydlo.uslugi import zlozenia
from tests.conftest import NIP_TESTOWY, REPO_ROOT, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"
_DOSTAWCA_A = ("Dostawca Alfa Ireland, Limited", "IE", "IE1234567FA")
_DOSTAWCA_B = ("Dostawca Beta, LLC", "US", "EU123456789")


@pytest.fixture
def _zegar_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Daty zapłaty z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))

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


class _DzisZamrozone(date):
    """Dzisiaj ustalone na 20.12.2026: korekta kosztu idzie w miesiącu zmiany, a wynik testu nie może
    zależeć od daty, w której bieg się odbywa (remanent zasiany jest tylko za 2026)."""

    @classmethod
    def today(cls) -> date:
        return date(2026, 12, 20)


@pytest.fixture(autouse=True)
def _dzis_zamrozone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zakupy_zagraniczne, "date", _DzisZamrozone)


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: zakup zagraniczny")


def _dodaj(cfg, conn, faktura, **dodatkowe):
    data, numer, (nazwa, kraj, nr_vat), waluta, netto, kurs, tabela, _koszt, _vat = faktura
    dodatkowe.setdefault("potwierdzam_art_28b", True)
    if dodatkowe.get("usluga_zwolniona") is not True:
        dodatkowe.setdefault("odliczenie", "pelne")
        dodatkowe.setdefault("stawka_vat", "23")
    dodatkowe.setdefault("adres_dostawcy", "Testowa 1, Dublin")
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=_kontekst(),
        numer_faktury=numer,
        nazwa_dostawcy=nazwa,
        kraj_dostawcy=kraj,
        nr_vat_dostawcy=nr_vat,
        data_wystawienia=data,
        data_wykonania=data,
        data_zaplaty=data,
        waluta=waluta,
        kwota_netto=netto,
        kurs_nbp=kurs,
        tabela_nbp=tabela,
        kurs_vat=kurs,
        tabela_vat=tabela,
        **dodatkowe,
    )


def _dodaj_wszystkie(cfg, conn) -> None:
    for faktura in _FAKTURY:
        _dodaj(cfg, conn, faktura)


def test_zakup_zagraniczny_powyzej_progu_bez_flagi_ostrzega_w_wyniku(cfg, conn):
    """MEDIUM 4: import usług nie ma flagi środka, więc zakup powyżej 10 000 zł
    idzie w całości do kosztów. Wynik ma to powiedzieć wprost."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg,
        conn,
        ("2026-09-08", "DA-WARN", _DOSTAWCA_A, "PLN", "12000.00", None, None, "12000.00", "0"),
    )
    assert wynik.koszt_pln == Decimal("12000.00")
    assert "Jeśli to środek trwały" in wynik.opis_kosztu


def test_zakup_zagraniczny_ponizej_progu_nie_ostrzega(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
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


def _vat_importu_z_bazy(conn: sqlite3.Connection, okres: str) -> Decimal:
    """VAT importu usług za okres z bazy: K_28 albo K_30 w `rejestr_vat_import_uslug` (okres dnia obowiązku).
    Ten sam VAT wchodzi też do K_43 po stronie zakupu (`rejestr_vat_zakup`), więc sumujemy jedną stron
    i sprawdzamy, że druga ma tę samą kwotę dla każdego wiersza, a nie dodajemy obu."""
    import_k = conn.execute(
        "SELECT COALESCE(k_28, k_30) FROM rejestr_vat_import_uslug WHERE okres = ?", (okres,)
    ).fetchall()
    zakup_k = conn.execute(
        "SELECT k_43 FROM rejestr_vat_zakup WHERE okres = ? AND k_43 IS NOT NULL", (okres,)
    ).fetchall()
    suma_import = sum((Decimal(w[0]) for w in import_k), Decimal("0"))
    assert sorted(Decimal(w[0]) for w in zakup_k) == sorted(Decimal(w[0]) for w in import_k)
    return suma_import


def _jpk(conn, cfg, okres, uzasadnienie=None):
    _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
    return v7m.generuj(
        conn, cfg, okres, data_wytworzenia=datetime(2026, 12, 20, 8, 0, 0), uzasadnienie=uzasadnienie
    )


def _wiersze_xml(xml: bytes, element: str) -> list[dict[str, str]]:
    ns = {"j": "http://crd.gov.pl/wzor/2025/12/19/14090/"}
    korzen = etree.fromstring(xml)
    wynik = []
    for wiersz in korzen.iterfind(f".//j:{element}", ns):
        wynik.append({etree.QName(p).localname: (p.text or "") for p in wiersz})
    return wynik


def test_faktura_w_euro_po_kursie_nbp_koszt_i_vat_importu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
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
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURY[3])

    assert wynik.koszt_pln == Decimal("77.77")
    assert wynik.podatek_import_pln == Decimal("17.89")


def test_wybor_vat_do_kosztow_podnosi_koszt_do_954_23(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    # Polski VAT od sprzedawcy: 41,40 EUR × 4,3100 = 178,43 zł. Wliczony do
    # kosztów daje 775,80 + 178,43 = 954,23; niewliczony zostawia 775,80.
    wynik = _dodaj(cfg, conn, _FAKTURY[0], kwota_vat="41.40", vat_do_kosztow=True)

    assert wynik.koszt_pln == Decimal("954.23")
    assert _koszty_kpir(conn, "2026-09") == Decimal("954.23")
    # Import usług liczy się od netto, nie od kosztu z obcym VAT.
    assert wynik.podatek_import_pln == Decimal("178.43")


def test_vat_od_sprzedawcy_bez_decyzji_odmowa(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError):
        _dodaj(cfg, conn, _FAKTURY[0], kwota_vat="41.40")

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


def test_sumy_miesiecy_z_wyboru_wlasciciela(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj_wszystkie(cfg, conn)

    for miesiac, oczekiwany in _KOSZTY_MIESIECY.items():
        assert _koszty_kpir(conn, miesiac) == Decimal(oczekiwany), miesiac
    # VAT importu z bazy: K_28/K_30 (import usług, okres obowiązku) i K_43 (zakup, okres prawa do odliczenia).
    # Ręcznie z faktur po okresie obowiązku: wrzesień 178,43 + 168,10 = 346,53; październik 168,10 (DA-0003)
    # + 17,89 (DA-0004) + 168,10 (DA-0005) + 4,68 (DB-0001) + 9,03 (DB-0002) = 367,80; listopad 536,29.
    vat_importu = {miesiac: _vat_importu_z_bazy(conn, miesiac) for miesiac in _KOSZTY_MIESIECY}
    assert vat_importu == {
        "2026-09": Decimal("346.53"),
        "2026-10": Decimal("367.80"),
        "2026-11": Decimal("536.29"),
    }


def test_zaliczka_pit_za_pazdziernik_0_a_za_listopad_107(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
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
    oznacz_profil_vat(conn, status_vat="czynny")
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
    oznacz_profil_vat(conn, status_vat="czynny")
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
    oznacz_profil_vat(conn, status_vat="czynny")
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
    # Plik złożony poza programem: kwoty P_51 nie ma w bazie, więc korekta wymaga uzasadnienia.
    korekta = _jpk(conn, cfg, "2026-09", uzasadnienie="Pominięta faktura zakupu")

    assert korekta.dane.cel_zlozenia == 2
    assert b'<CelZlozenia poz="P_7">2</CelZlozenia>' in korekta.xml_bytes
    assert walidator.waliduj(korekta.xml_bytes).ok is True
    assert korekta.sciezka_xml.name.endswith("_korekta.xml")
    assert korekta.sciezka_xml != pierwotna.sciezka_xml


def test_ta_sama_faktura_drugi_raz_odmowa_bez_podwojenia_kosztu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, _FAKTURY[0])

    with pytest.raises(NieprawidloweDaneError, match="jest już w programie"):
        _dodaj(cfg, conn, _FAKTURY[0])

    assert _koszty_kpir(conn, "2026-09") == Decimal("775.80")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 1


def _dodaj_z_datami(cfg, conn, *, wystawienia, wykonania, zaplaty, numer, waluta="EUR", netto="1000.00", **kursy):
    kursy.setdefault("potwierdzam_art_28b", True)
    if kursy.get("usluga_zwolniona") is not True:
        kursy.setdefault("odliczenie", "pelne")
        kursy.setdefault("stawka_vat", "23")
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=_kontekst(),
        numer_faktury=numer,
        nazwa_dostawcy=_DOSTAWCA_A[0],
        kraj_dostawcy=_DOSTAWCA_A[1],
        nr_vat_dostawcy=_DOSTAWCA_A[2],
        adres_dostawcy="Testowa 1, Dublin",
        data_wystawienia=wystawienia,
        data_wykonania=wykonania,
        data_zaplaty=zaplaty,
        waluta=waluta,
        kwota_netto=netto,
        **kursy,
    )


def _remanent_2027(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )


def test_import_usluga_za_11_2026_zaplacona_12_2026_ma_okres_vat_z_wykonania(cfg, conn):
    """Usługa wykonana 30.11.2026, faktura i zapłata 3.12.2026. Dzień obowiązku to
    30.11 (art. 19a ust. 1 i 8, zapłata po wykonaniu), więc okres VAT 11.2026 i kurs VAT
    z ostatniego dnia roboczego przed 30.11, czyli 27.11 (kurs 4,2000). Kurs kosztu PIT
    z dnia przed wystawieniem, 2.12 (kurs 4,3000). Ręcznie: VAT 1000 x 4,2000 = 4200,00 zł,
    23% = 966,00 zł; koszt 1000 x 4,3000 = 4300,00 zł w KPiR za 12.2026."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2026-12-03", wykonania="2026-11-30", zaplaty="2026-12-03",
        numer="DA-VAT-1", kurs_nbp="4,3000", tabela_nbp="233/A/NBP/2026",
        kurs_vat="4,2000", tabela_vat="232/A/NBP/2026",
    )

    assert (wynik.okres, wynik.okres_vat) == ("2026-12", "2026-11")
    assert wynik.koszt_pln == Decimal("4300.00")
    assert wynik.podatek_import_pln == Decimal("966.00")
    assert _koszty_kpir(conn, "2026-12") == Decimal("4300.00")
    assert [tuple(w) for w in conn.execute("SELECT okres, k_29, k_30, kurs_vat, tabela_vat FROM rejestr_vat_import_uslug").fetchall()] == [
        ("2026-11", "4200.00", "966.00", "4.2000", "232/A/NBP/2026")
    ]
    assert [tuple(w) for w in conn.execute(
        "SELECT okres, k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = 'DA-VAT-1'"
    ).fetchall()] == [("2026-11", "4200.00", "966.00")]


def test_zaplata_10_12_2026_daje_ten_sam_okres_vat(cfg, conn):
    # Zapłata po wykonaniu (30.11) nie przesuwa obowiązku: wynik jak przy zapłacie w dniu wystawienia.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2026-12-03", wykonania="2026-11-30", zaplaty="2026-12-10",
        numer="DA-VAT-2", kurs_nbp="4,3000", tabela_nbp="233/A/NBP/2026",
        kurs_vat="4,2000", tabela_vat="232/A/NBP/2026",
    )
    assert (wynik.okres, wynik.okres_vat) == ("2026-12", "2026-11")
    assert wynik.podatek_import_pln == Decimal("966.00")


def test_zaplata_przed_wykonaniem_przesuwa_okres_vat_i_wymaga_kursu_z_tego_dnia(cfg, conn):
    """Zapłata 25.11, usługa 2.12, faktura 3.12: obowiązek powstaje z zapłatą (art. 19a ust. 8),
    więc okres VAT 11.2026, a kurs VAT z ostatniego dnia roboczego przed 25.11. Bez tego kursu
    odmowa, która podaje datę obowiązku."""
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="2026-11-25"):
        _dodaj_z_datami(
            cfg, conn, wystawienia="2026-12-03", wykonania="2026-12-02", zaplaty="2026-11-25",
            numer="DA-VAT-3", kurs_nbp="4,3000", tabela_nbp="233/A/NBP/2026",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0

    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2026-12-03", wykonania="2026-12-02", zaplaty="2026-11-25",
        numer="DA-VAT-3", kurs_nbp="4,3000", tabela_nbp="233/A/NBP/2026",
        kurs_vat="4,1000", tabela_vat="225/A/NBP/2026",
    )
    assert (wynik.okres, wynik.okres_vat) == ("2026-12", "2026-11")
    # 1000 x 4,1000 = 4100,00 zł; 23% = 943,00 zł.
    assert wynik.podatek_import_pln == Decimal("943.00")
    assert [tuple(w) for w in conn.execute("SELECT okres FROM rejestr_vat_import_uslug").fetchall()] == [("2026-11",)]


def test_zmiana_stawki_importu_zmienia_podatek_w_tym_samym_scenariuszu(cfg, conn, monkeypatch):
    """Ten sam scenariusz co w teście 11.2026 (netto VAT 1000 x 4,2000 = 4200,00 zł). Ze stawką 23%
    VAT to 966,00 zł; z podmienioną wartością klucza 22% ma wyjść 4200,00 x 22% = 924,00 zł.
    Dowód, że wynik czyta rejestr, a nie stałą wpisaną w kod."""
    oznacz_profil_vat(conn, status_vat="czynny")
    monkeypatch.setattr(
        rejestr_regul,
        "REGULY",
        tuple(
            dataclasses.replace(r, wartosc=Decimal("0.22"))
            if r.klucz == rejestr_regul.VAT_STAWKA_PODSTAWOWA
            else r
            for r in rejestr_regul.REGULY
        ),
    )
    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2026-12-03", wykonania="2026-11-30", zaplaty="2026-12-03",
        numer="DA-VAT-STAWKA", kurs_nbp="4,3000", tabela_nbp="233/A/NBP/2026",
        kurs_vat="4,2000", tabela_vat="232/A/NBP/2026",
    )
    assert wynik.podatek_import_pln == Decimal("924.00")
    assert [tuple(w) for w in conn.execute("SELECT k_30 FROM rejestr_vat_import_uslug").fetchall()] == [("924.00",)]


def test_brak_daty_wykonania_to_odmowa_bez_zapisu(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="Podaj datę wykonania"):
        _dodaj_z_datami(
            cfg, conn, wystawienia="2026-09-08", wykonania="", zaplaty="2026-09-08",
            numer="DA-NOWY", kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2026",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


@pytest.mark.usefixtures("_zegar_2027")
def test_od_2027_usluga_zwolniona_u_dostawcy_wylacza_import_koszt_zostaje(cfg, conn):
    """Usługa finansowa za 500 zł (PLN), obowiązek 4.01.2027, zwolniona u usługodawcy: art. 17
    ust. 1k ustawy o VAT. Brak K_27-K_30 i K_42/K_43; koszt 500,00 zł zostaje w KPiR za 01.2027.
    Bez odpowiedzi o zwolnieniu odmowa."""
    oznacz_profil_vat(conn, status_vat="czynny")
    _remanent_2027(conn)
    with pytest.raises(NieprawidloweDaneError, match="Podaj, czy"):
        _dodaj_z_datami(
            cfg, conn, wystawienia="2027-01-04", wykonania="2027-01-04", zaplaty="2027-01-04",
            numer="DA-FIN-1", waluta="PLN", netto="500.00",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0

    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2027-01-04", wykonania="2027-01-04", zaplaty="2027-01-04",
        numer="DA-FIN-1", waluta="PLN", netto="500.00", usluga_zwolniona=True,
    )
    assert wynik.pola_jpk is None and wynik.okres_vat is None and wynik.podatek_import_pln is None
    assert wynik.rejestr_import_id is None and wynik.rejestr_zakup_id is None
    assert _koszty_kpir(conn, "2027-01") == Decimal("500.00")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


@pytest.mark.usefixtures("_zegar_2027")
def test_od_2027_usluga_zwolniona_ze_srodkiem_trafia_do_skrzynki(cfg, conn):
    """Usługa finansowa za 12 000 zł (PLN), zwolniona u usługodawcy (art. 17 ust. 1k), oznaczona jako środek trwały.
    Bez importu VAT i bez wiersza rejestru flagę trzyma faktura: wartość początkowa to netto 12 000 zł > 10 000 zł,
    koszt w KPiR zero, a skrzynka pokazuje pozycję z wartością 12 000 zł."""
    oznacz_profil_vat(conn, status_vat="czynny")
    _remanent_2027(conn)
    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2027-01-04", wykonania="2027-01-04", zaplaty="2027-01-04",
        numer="DA-FIN-2", waluta="PLN", netto="12000.00", usluga_zwolniona=True, srodek_trwaly=True,
    )
    assert wynik.rejestr_zakup_id is None
    assert _koszty_kpir(conn, "2027-01") == Decimal("0")
    (pozycja,) = uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)
    assert pozycja.wartosc == Decimal("12000.00")


@pytest.mark.usefixtures("_zegar_2027")
def test_od_2027_bez_zwolnienia_jest_import_k_29_k_30(cfg, conn):
    # Bez zwolnienia (nie) import działa jak dotychczas: 500 zł netto, VAT 23% = 115,00 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    _remanent_2027(conn)
    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2027-01-04", wykonania="2027-01-04", zaplaty="2027-01-04",
        numer="DA-FIN-2", waluta="PLN", netto="500.00", usluga_zwolniona=False,
    )
    assert (wynik.pola_jpk, wynik.okres_vat) == ("K_29/K_30", "2027-01")
    assert [tuple(w) for w in conn.execute("SELECT okres, k_29, k_30 FROM rejestr_vat_import_uslug").fetchall()] == [
        ("2027-01", "500.00", "115.00")
    ]
    assert [tuple(w) for w in conn.execute("SELECT okres, k_42, k_43 FROM rejestr_vat_zakup").fetchall()] == [
        ("2027-01", "500.00", "115.00")
    ]


def test_zwolnienie_przed_2027_i_kurs_vat_przy_pln_to_odmowa(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="od 1.01.2027"):
        _dodaj_z_datami(
            cfg, conn, wystawienia="2026-09-08", wykonania="2026-09-08", zaplaty="2026-09-08",
            numer="DA-OLD", waluta="PLN", netto="500.00", usluga_zwolniona=True,
        )
    with pytest.raises(NieprawidloweDaneError, match="nie ma kursu VAT"):
        _dodaj_z_datami(
            cfg, conn, wystawienia="2026-09-08", wykonania="2026-09-08", zaplaty="2026-09-08",
            numer="DA-OLD", waluta="PLN", netto="500.00", kurs_vat="4,3100", tabela_vat="173/A/NBP/2026",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_waluta_obca_bez_kursu_odmowa_i_brak_zapisu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _FAKTURY[0]
    with pytest.raises(NieprawidloweDaneError, match="kurs"):
        zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
            cfg,
            conn,
            kontekst=_kontekst(),
            odliczenie="pelne",
            numer_faktury=faktura[1],
            nazwa_dostawcy=faktura[2][0],
            kraj_dostawcy="IE",
            nr_vat_dostawcy=faktura[2][2],
            adres_dostawcy="Testowa 1, Dublin",
            data_wystawienia=faktura[0],
            data_wykonania=faktura[0],
            data_zaplaty=faktura[0],
            waluta="EUR",
            kwota_netto="180.00",
            potwierdzam_art_28b=True,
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
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DA-0001", "--dostawca", "Dostawca Alfa Ireland, Limited",
        "--kraj", "IE", "--nr-vat", "IE1234567FA", "--adres-dostawcy", "Testowa 1, Dublin",
        "--data-wystawienia", "2026-09-08", "--data-wykonania", "2026-09-08", "--data-zaplaty", "2026-09-08",
        "--waluta", "EUR", "--netto", "180,00", "--kurs", "4,3100", "--odliczenie", "pelne", "--stawka", "23",
        "--potwierdzam-art-28b",
        "--tabela", "173/A/NBP/2026", "--kurs-vat", "4,3100", "--tabela-vat", "173/A/NBP/2026",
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
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DA-0001", "--dostawca", "Dostawca Alfa Ireland, Limited",
        "--kraj", "IE", "--nr-vat", "IE1234567FA", "--adres-dostawcy", "Testowa 1, Dublin",
        "--data-wystawienia", "2026-09-08", "--data-wykonania", "2026-09-08", "--data-zaplaty", "2026-09-08",
        "--waluta", "EUR", "--netto", "180,00", "--odliczenie", "pelne", "--potwierdzam-art-28b",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "kurs" in wydruk
    assert "Traceback" not in wydruk


_IMPORT_10000 = ("2026-09-08", "DA-ODL-1", _DOSTAWCA_A, "PLN", "10000.00", None, None, "10000.00", "0")


def test_import_uslugi_pelne_odliczenie_daje_naliczony_rowny_naleznemu(cfg, conn):
    # Import usługi 10 000 zł netto w PLN, stawka 23 %: należny 10 000 × 23 % = 2 300 zł (art. 28b i 41 ust. 1).
    # Przy pełnym prawie naliczony też 2 300 zł (art. 86 ust. 2 pkt 4 lit. a), K_42 to 10 000 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert [tuple(w) for w in conn.execute(
        "SELECT okres, k_42, k_43, prawo_do_odliczenia FROM rejestr_vat_zakup"
    ).fetchall()] == [("2026-09", "10000.00", "2300.00", "pelne")]
    assert "do odliczenia 2300.00 zł (K_43)" in wynik.opis_vat


def test_nieczynny_nabywca_nie_dostaje_pelnego_pojazdu_ani_proporcji_importu_uslug(cfg, conn):
    # C328#2, art. 88 ust. 4 ustawy o VAT: niezarejestrowany nie odlicza VAT z importu usługi. Należny to
    # 10 000 zł × 23 % = 2 300 zł (ten sam import co wyżej). Każde prawo inne niż „brak” to odmowa bez wiersza
    # rejestru i bez faktury w bazie; koszt w KPiR też nie powstaje.
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    for odliczenie in ("pelne", "pojazd-50", "proporcja-art90"):
        with pytest.raises(NieprawidloweDaneError, match="nieczynny") as blad:
            _dodaj(cfg, conn, _IMPORT_10000, odliczenie=odliczenie)
        assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


def test_import_uslugi_zapisuje_date_sprzedazy_dla_jpk_gdy_wykonanie_przed_wystawieniem(cfg, conn):
    # Usługa wykonana 30.09.2026, faktura z 5.10.2026, zapłata tego samego dnia co wystawienie. Obowiązek (art. 19a
    # ust. 1) to dzień wykonania, więc okres VAT to wrzesień, a DataSprzedazy w JPK to 2026-09-30, nie data faktury.
    # Kwota: 10 000 zł netto w PLN, 10 000 × 23 % = 2 300 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj_z_datami(
        cfg, conn, wystawienia="2026-10-05", wykonania="2026-09-30", zaplaty="2026-10-05",
        numer="DA-SPRZ-1", waluta="PLN", netto="10000.00", odliczenie="pelne",
    )
    assert [tuple(w) for w in conn.execute(
        "SELECT okres, data_wystawienia, data_sprzedazy, k_29, k_30 FROM rejestr_vat_import_uslug"
    ).fetchall()] == [("2026-09", "2026-10-05", "2026-09-30", "10000.00", "2300.00")]


def test_import_uslugi_zapisuje_zaplate_jako_date_sprzedazy_gdy_zaplata_przed_wykonaniem(cfg, conn):
    # Zaliczka zapłacona 20.09.2026, usługa wykonana 30.09.2026, faktura z 5.10.2026: obowiązek powstaje z zapłatą
    # (art. 19a ust. 8), więc okres to wrzesień, a DataSprzedazy to 2026-09-20, data otrzymania zapłaty.
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj_z_datami(
        cfg, conn, wystawienia="2026-10-05", wykonania="2026-09-30", zaplaty="2026-09-20",
        numer="DA-SPRZ-2", waluta="PLN", netto="10000.00", odliczenie="pelne",
    )
    assert [tuple(w) for w in conn.execute(
        "SELECT okres, data_sprzedazy FROM rejestr_vat_import_uslug"
    ).fetchall()] == [("2026-09", "2026-09-20")]


def test_zmiana_prawa_importu_zostawia_wpis_w_dzienniku_przed_i_po(cfg, conn):
    # Import 10 000 zł netto z VAT 2 300 zł, zapisany jako „pelne” (K_43 = 2 300 zł). Zmiana na „brak” idzie jako
    # poprawa błędu, bo dziś to inny miesiąc niż wrzesień. Dziennik ma wartości przed i po: K_43 znika, a prawo „brak”.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="brak",
        rodzaj_zmiany="poprawa_bledu",
    )
    assert [tuple(w) for w in conn.execute(
        "SELECT json_extract(dane_przed, '$.k_43'), json_extract(dane_przed, '$.prawo_do_odliczenia'), "
        "json_extract(dane_po, '$.k_43'), json_extract(dane_po, '$.prawo_do_odliczenia'), "
        "json_extract(dane_po, '$.prawo_do_odliczenia_importu') "
        "FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_import_uslug_odliczenie'"
    ).fetchall()] == [("2300.00", "pelne", None, "brak", "brak")]


def test_zasilenie_importu_zostawia_wpis_w_dzienniku(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    assert [tuple(w) for w in conn.execute(
        "SELECT json_extract(dane_po, '$.podatek'), json_extract(dane_po, '$.prawo_do_odliczenia') "
        "FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_import_uslug_zasilony'"
    ).fetchall()] == [("2300.00", "pelne")]


def test_import_uslugi_bez_stawki_odmawia_przed_zapisem(cfg, conn):
    # Program nie zakłada stawki importu usługi: bez wyboru 23, 8 albo 5 % to odmowa, a nic nie jest zapisane.
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="Podaj 23, 8 albo 5") as blad:
        _dodaj(cfg, conn, _IMPORT_10000, stawka_vat=None)
    assert blad.value.kod == "rejestr_vat.zakup_poza_ksef"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0


@pytest.mark.parametrize("stawka", ["zw", "0", "25"])
def test_import_uslugi_stawka_spoza_23_8_5_odmawia_przed_zapisem(cfg, conn, stawka):
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="nie jest stawką importu usługi"):
        _dodaj(cfg, conn, _IMPORT_10000, stawka_vat=stawka)
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'").fetchone()[0] == 0


def test_import_uslugi_stawka_8_proc_daje_podatek_z_8_proc(cfg, conn):
    # 10 000 zł netto w PLN, stawka 8 %: należny 10 000 × 8 % = 800 zł. Pełne odliczenie: naliczony też 800 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, stawka_vat="8")
    assert wynik.podatek_import_pln == Decimal("800.00")
    assert [tuple(w) for w in conn.execute("SELECT k_29, k_30 FROM rejestr_vat_import_uslug").fetchall()] == [
        ("10000.00", "800.00")
    ]
    assert [tuple(w) for w in conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup").fetchall()] == [
        ("10000.00", "800.00")
    ]


def test_import_uslugi_proporcja_40_proc_daje_920_naliczonego(cfg, conn, monkeypatch):
    # Proporcja z art. 90 ust. 4 (zaokrąglona w górę) podana jako 40 %. Naliczony z 2 300 zł:
    # 2 300 × 40 % = 920 zł (art. 90 ust. 2). K_42 zostaje w pełnej wysokości, 10 000 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.40")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="proporcja-art90")
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43, prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "920.00", "czesciowe", "0.40")]
    assert "do odliczenia 920.00 zł (K_43)" in wynik.opis_vat


def test_import_uslugi_bez_wyboru_odliczenia_to_odmowa_bez_zapisu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="Wybierz prawo do odliczenia") as blad:
        _dodaj(cfg, conn, _IMPORT_10000, odliczenie=None)
    assert blad.value.kod == "rejestr_vat.nabycie_odliczenie"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


@pytest.mark.usefixtures("_zegar_2027")
def test_usluga_zwolniona_z_prawem_do_odliczenia_to_odmowa(cfg, conn):
    _remanent_2027(conn)
    with pytest.raises(NieprawidloweDaneError, match="zbędne") as blad:
        _dodaj_z_datami(
            cfg, conn, wystawienia="2027-01-04", wykonania="2027-01-04", zaplaty="2027-01-04",
            numer="DA-FIN-3", waluta="PLN", netto="500.00", usluga_zwolniona=True, odliczenie="pelne",
        )
    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_faktura_sprzed_migracji_bez_prawa_blokuje_jpk_do_wyboru(cfg, conn):
    # Faktura zapisana przed migracją 0216 nie ma wyboru (NULL): program nie zgaduje prawa, więc JPK za jej
    # okres odmawia i podaje polecenie. Po wyborze JPK ma K_42/K_43 jak przy zapisie z wyborem.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    conn.execute(
        "UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL WHERE id = ?", (wynik.faktura_zakupu_id,)
    )
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2026-09")
    assert blad.value.kod == "rejestr_vat.import_uslug_bez_odliczenia"
    assert f"--faktura {wynik.faktura_zakupu_id} --odliczenie" in str(blad.value)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
    )
    assert jpk_dane.zbierz(conn, "2026-09").k_43 == Decimal("0")

    # Zmiana z „brak” na „pelne” w innym miesiącu niż import to poprawa błędu (rodzaj wymagany od 362546fe).
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="pelne",
        rodzaj_zmiany="poprawa_bledu",
    )
    dane = jpk_dane.zbierz(conn, "2026-09")
    assert (dane.k_29, dane.k_30, dane.k_42, dane.k_43) == (
        Decimal("10000.00"), Decimal("2300.00"), Decimal("10000.00"), Decimal("2300.00"),
    )


def _zaksieguj_bez_vat_w_koszcie(monkeypatch: pytest.MonkeyPatch) -> None:
    """Księgowanie tak, jak działało przed tą poprawką: VAT nieodliczony nie wchodził do kosztu KPiR,
    a w dzienniku stoi 0. Taka faktura ma ten sam stan co zapis sprzed zmiany."""
    zaksieguj = kpir_model.zaksieguj_fakture_zakupu

    def bez_vat(conn, faktura_zakupu_id, **kwargs):
        kwargs["vat_nieodliczony"] = Decimal("0")
        return zaksieguj(conn, faktura_zakupu_id, **kwargs)

    monkeypatch.setattr(kpir_model, "zaksieguj_fakture_zakupu", bez_vat)


def _wpisy_korekty_kosztu(conn: sqlite3.Connection) -> list[tuple[Decimal, Decimal]]:
    """(kol. 10 przychod, kol. 15 koszt) wpisów korekty kosztu o VAT, w kolejności zapisu."""
    return [
        (Decimal(przychod), Decimal(koszt))
        for przychod, koszt in conn.execute(
            "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE zrodlo_typ = 'dowod_wewnetrzny' ORDER BY id"
        ).fetchall()
    ]


def test_zmiana_prawa_faktury_sprzed_poprawki_nie_zdejmuje_vat_z_kosztu(cfg, conn, monkeypatch):
    # Zapis sprzed poprawki ma koszt netto 10 000 zł, bo VAT nieodliczony do KPiR nie wchodził. Zmiana na
    # "pełne" nie zmienia zapisanego kosztu: nie ma czego zdjąć, więc nie ma korekty.
    oznacz_profil_vat(conn, status_vat="czynny")
    _zaksieguj_bez_vat_w_koszcie(monkeypatch)
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="brak")
    assert _koszty_kpir(conn, "2026-09") == Decimal("10000.00")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="pelne",
        rodzaj_zmiany="poprawa_bledu",
    )

    assert _koszty_kpir(conn, "2026-09") == Decimal("10000.00")
    assert _wpisy_korekty_kosztu(conn) == []


def test_zmiana_pojazd_na_brak_dla_faktury_sprzed_poprawki_dopisuje_caly_vat(cfg, conn, monkeypatch):
    # Zapis sprzed poprawki: koszt 10 000 zł bez VAT. Zmiana z "pojazd-50" na "brak" dopisuje do kosztu
    # cały VAT 2 300 zł (wynik 12 300 zł), a nie 2 300 - 1 150 = 1 150 zł: 1 150 zł nigdy nie weszło do kosztu.
    # Proporcja art. 90 ustawiona na 100 %: udział 50 % daje połowę VAT, czyli 1 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    _zaksieguj_bez_vat_w_koszcie(monkeypatch)
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )
    assert _koszty_kpir(conn, "2026-09") == Decimal("10000.00")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="brak",
        rodzaj_zmiany="poprawa_bledu",
    )

    assert _koszty_kpir(conn, "2026-09") == Decimal("12300.00")
    assert _wpisy_korekty_kosztu(conn) == [(Decimal("0"), Decimal("2300"))]


def test_zmiana_samej_proporcji_w_zamknietym_okresie_pyta_o_rodzaj(cfg, conn, monkeypatch):
    # Import z 09.2026 zapisany z "pojazd-50" przy proporcji roku 100 %: K_43 liczy 50 % VAT, czyli proporcja 0,5. Ponowny
    # wybór "proporcja-art90" przy proporcji 40 % nie zmienia prawa ("czesciowe" w obu), ale zmienia odliczenie w
    # zamkniętym okresie: 2 300 × 0,4 = 920 zł zamiast 1 150 zł. Bez rodzaju zmiany program ma odmówić, jak przy zmianie prawa.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    _zaksieguj_bez_vat_w_koszcie(monkeypatch)
    # pojazd-50 wymaga rodzaju samochodu (podstawa pojazd_86a); test bada zmianę odliczenia, więc `bez_limitu`.
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.4")))

    with pytest.raises(NieprawidloweDaneError):
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="proporcja-art90",
        )
    proporcja = conn.execute(
        "SELECT proporcja_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0]
    assert proporcja == "0.5"


def test_zmiana_prawa_po_zaksiegowaniu_w_tej_galezi_zdejmuje_i_dopisuje_vat(cfg, conn):
    # Zapis w tej gałęzi: "brak" daje koszt 12 300 zł (netto i cały VAT). Zmiana na "pełne" zdejmuje 2 300 zł,
    # a powrót na "brak" dopisuje je z powrotem. Druga zmiana czyta VAT po pierwszej korekcie, nie zapis sprzed niej.
    # Korekta idzie w miesiąc importu (wrzesień 2026), a nie w miesiąc zmiany: tam są koszty, więc zdjęcie VAT
    # zmniejsza kol. 15 (bez przychodu w kol. 10), a powrót na „brak” dopisuje go z powrotem do kol. 15.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="brak")
    assert _koszty_kpir(conn, "2026-09") == Decimal("12300.00")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="pelne",
        rodzaj_zmiany="poprawa_bledu",
    )
    assert _wpisy_korekty_kosztu(conn) == [(Decimal("0"), Decimal("-2300"))]

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="brak",
        rodzaj_zmiany="poprawa_bledu",
    )
    assert _wpisy_korekty_kosztu(conn) == [(Decimal("0"), Decimal("-2300")), (Decimal("0"), Decimal("2300"))]
    assert _koszty_kpir(conn, "2026-09") == Decimal("12300.00")


def _zasiej_stan_sprzed_0144(conn: sqlite3.Connection, faktura_zakupu_id: int) -> None:
    """Faktura spoza KSeF tak, jak ją zapisał kod przed migracją 0144 (dzień obowiązku, kursy VAT, podstawa
    VAT w PLN) i 0216 (prawo do odliczenia). Wiersze rejestru VAT zostają takie, jakie zapisał dawny kod."""
    conn.execute(
        "UPDATE faktura_zakupu SET data_obowiazku = NULL, kurs_vat = NULL, tabela_vat = NULL, "
        "netto_vat_pln = NULL, usluga_zwolniona = NULL, prawo_do_odliczenia_importu = NULL, "
        "proporcja_odliczenia_importu = NULL WHERE id = ?",
        (faktura_zakupu_id,),
    )
    conn.commit()


def test_faktura_sprzed_0144_bez_dnia_obowiazku_odlicza_sie_jak_dawny_wiersz(cfg, conn):
    # Import 10 000 zł netto w PLN, stawka 23 % (art. 28b i 41 ust. 1): należny 2 300 zł. Dawny wiersz
    # miał K_42 = podstawę 10 000 zł i K_43 = VAT 2 300 zł (pełne odliczenie). Po wyborze pełnego JPK ma
    # to samo: K_42/K_43 równe K_29/K_30 z wiersza sprzedaży.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    _zasiej_stan_sprzed_0144(conn, wynik.faktura_zakupu_id)

    with pytest.raises(NieprawidloweDaneError) as blad:
        jpk_dane.zbierz(conn, "2026-09")
    assert blad.value.kod == "rejestr_vat.import_uslug_bez_odliczenia"
    assert f"--faktura {wynik.faktura_zakupu_id} --odliczenie" in str(blad.value)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
    )
    dane = jpk_dane.zbierz(conn, "2026-09")
    assert (dane.k_29, dane.k_30, dane.k_42, dane.k_43) == (
        Decimal("10000.00"), Decimal("2300.00"), Decimal("10000.00"), Decimal("2300.00"),
    )
    assert [tuple(w) for w in conn.execute(
        "SELECT okres, k_42, k_43, prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zakup"
    ).fetchall()] == [("2026-09", "10000.00", "2300.00", "pelne", None)]


def test_faktura_sprzed_0144_proporcja_art90_bierze_rok_z_okresu_wiersza(cfg, conn, monkeypatch):
    # Brak dnia obowiązku: rok do proporcji z art. 90 to rok okresu wiersza rejestru (2026-09), nie rok
    # z kalendarza. Proporcja 40 %: naliczony 2 300 × 40 % = 920 zł (art. 90 ust. 2), K_42 zostaje 10 000 zł.
    lata: list[int] = []

    def proporcja_roku(_conn, rok):
        lata.append(rok)
        return SimpleNamespace(proporcja=Decimal("0.40"))

    monkeypatch.setattr(korekty_vat, "proporcja_roku", proporcja_roku)
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    _zasiej_stan_sprzed_0144(conn, wynik.faktura_zakupu_id)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="proporcja-art90"
    )
    assert lata == [2026]
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43, prawo_do_odliczenia, proporcja_odliczenia FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "920.00", "czesciowe", "0.40")]


def test_faktura_bez_dnia_obowiazku_i_bez_wiersza_importu_to_odmowa_bez_zapisu(cfg, conn):
    # Brak obu źródeł roku to odmowa, nie zgadywanie roku i nie zapis prawa.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne")
    _zasiej_stan_sprzed_0144(conn, wynik.faktura_zakupu_id)
    conn.execute("DELETE FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="z obowiązkiem podatkowym VAT") as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
        )
    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    assert conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] is None


def test_cli_import_uslug_odliczenie_uzupelnia_fakture_sprzed_migracji(cfg, tmp_path):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    wynik = _dodaj(cfg, baza, _IMPORT_10000, odliczenie="pelne")
    _zasiej_stan_sprzed_0144(baza, wynik.faktura_zakupu_id)
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "rejestr-vat", "import-uslug-odliczenie", "--faktura", str(wynik.faktura_zakupu_id), "--odliczenie", "pelne",
    ])
    assert kod == 0
    baza = db.polacz(sciezka_bazy)
    assert baza.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] == "pelne"
    assert tuple(baza.execute("SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup").fetchone()) == ("pelne", "2300.00")
    assert jpk_dane.zbierz(baza, "2026-09").k_43 == Decimal("2300.00")
    baza.close()


def test_cli_import_uslug_odliczenie_dopisuje_date_zaplaty(cfg, tmp_path, monkeypatch):
    # Faktura zapisana z „brak” i bez daty zapłaty. CLI dopisuje datę i „pełne”. Data równa dniu obowiązku z bazy
    # nie przesuwa go, więc kwoty idą jak przy zapisie: 10 000 zł netto x 23 % = 2 300 zł (ręcznie).
    # Zegar stoi po dacie faktury, a zmiana w innym miesiącu niż import wymaga rodzaju zmiany (poprawa błedu).
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 12, 31, 10, 0, tzinfo=UTC))
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    wynik = _dodaj_z_datami(
        cfg, baza, wystawienia="2026-09-08", wykonania="2026-09-08", zaplaty="", numer="DA-ODL-1",
        waluta="PLN", netto="10000.00", odliczenie="brak",
    )
    dzien = baza.execute("SELECT data_obowiazku FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)).fetchone()[0]
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "rejestr-vat", "import-uslug-odliczenie", "--faktura", str(wynik.faktura_zakupu_id),
        "--odliczenie", "pelne", "--data-zaplaty", dzien, "--rodzaj", "poprawa-bledu",
    ])
    assert kod == 0
    baza = db.polacz(sciezka_bazy)
    assert tuple(baza.execute(
        "SELECT data_zaplaty, prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()) == (dzien, "pelne")
    assert tuple(baza.execute("SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup").fetchone()) == ("pelne", "2300.00")
    baza.close()


def test_polecenie_z_odmowy_wykonuje_sie_doslownie_w_innym_miesiacu(cfg, tmp_path, monkeypatch):
    # Metoda kasowa, import 10 000,00 zł netto z 08.09.2026, prawo „brak”. Zmiana na „proporcja z art. 90” 40 % w marcu 2027
    # bez daty zapłaty odmawia, a polecenie niesie każdy podany parametr. Wpisane dosłownie z datą z tego samego dnia
    # obowiązku zapisuje prawo: 10 000 zł x 23 % = 2 300 zł VAT, x 40 % = 920 zł naliczonego (ręcznie).
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    # Metoda kasowa wymaga JPK kwartalnego (art. 99 ust. 2 ustawy o VAT).
    oznacz_profil_vat(baza, status_vat="czynny", czestotliwosc_jpk="kwartalna")
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    pid = baza.execute("SELECT id FROM profil_podatkowy ORDER BY id").fetchone()[0]
    podatki_profil.ustaw_metode_kasowa(baza, profil_id=pid, metoda_kasowa=True)
    wynik = _dodaj_z_datami(
        cfg, baza, wystawienia="2026-09-08", wykonania="2026-09-08", zaplaty="", numer="DA-ODL-1",
        waluta="PLN", netto="10000.00", odliczenie="brak",
    )

    with pytest.raises(VatJpkError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            baza,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="proporcja-art90",
            rodzaj_zmiany="poprawa_bledu",
            proporcja_szacunkowa="0,4",
        )
    polecenie = str(blad.value).split("podaj ją w poleceniu: ", 1)[1].split(", także w oknie", 1)[0]
    assert polecenie == (
        f"rejestr-vat import-uslug-odliczenie --faktura {wynik.faktura_zakupu_id} --odliczenie proporcja-art90 "
        "--rodzaj poprawa-bledu --proporcja-szacunkowa 0,4 --data-zaplaty RRRR-MM-DD"
    )
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        *shlex.split(polecenie.replace("RRRR-MM-DD", "2026-09-08")),
    ])
    assert kod == 0
    baza = db.polacz(sciezka_bazy)
    assert tuple(baza.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()) == ("czesciowe", "920.00")
    assert baza.execute(
        "SELECT data_zaplaty FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] == "2026-09-08"
    baza.close()


def test_cli_wypisuje_zdanie_o_zlozonym_jpk(cfg, tmp_path, capsys):
    # Pełne (10 000 zł x 23 % = 2 300 zł) zmienione na „brak” w okresie 2026-09 już złożonego JPK: zmiana K_43 nie
    # dotrze do pliku bez korekty, więc CLI ma to powiedzieć na wyjściu.
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    wynik = _dodaj(cfg, baza, _IMPORT_10000, odliczenie="pelne")
    baza.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')"
    )
    baza.commit()
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "rejestr-vat", "import-uslug-odliczenie", "--faktura", str(wynik.faktura_zakupu_id),
        "--odliczenie", "brak", "--rodzaj", "poprawa-bledu",
    ])
    assert kod == 0
    assert "JPK za 2026-09 jest już złożony albo wysłany" in capsys.readouterr().out


def test_cli_koszt_poza_programem_przechodzi_do_uslugi(cfg, tmp_path, capsys):
    """Import 10 000 zł netto z 8.09.2026, VAT 23 % = 2 300 zł (ręcznie), pełne odliczenie, potem zamknięty wrzesień.
    Zmiana na „brak” bez `--koszt-poza-programem` kończy się odmową z kodem 1 i podpowiedzią flagi. Z flagą kod 0,
    a wynik niesie korektę kosztu 2 300 zł: cały VAT z pełnego odliczenia wchodzi do kosztu."""
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    wynik = _dodaj(cfg, baza, _IMPORT_10000, odliczenie="pelne")
    kpir_zamkniecie.zamknij_miesiac(baza, "2026-09")
    baza.close()
    polecenie = [
        "--config", str(tmp_path / "config.toml"),
        "rejestr-vat", "import-uslug-odliczenie", "--faktura", str(wynik.faktura_zakupu_id),
        "--odliczenie", "brak", "--rodzaj", "poprawa-bledu",
    ]

    assert main(polecenie) == 1
    assert "--koszt-poza-programem" in capsys.readouterr().out

    assert main([*polecenie, "--koszt-poza-programem"]) == 0
    assert "2300.00 zł" in capsys.readouterr().out


# Import usług od dostawcy spoza UE z numerem bez prefiksu (same cyfry) i adresem z faktury (K_5B). Dane syntetyczne.
_FAKTURA_USA = ("2026-10-05", "US-2026/10", ("Atlas Consulting Inc.", "US", "123456789"), "PLN", "500.00", None, None, None, None)
_ADRES_USA = "1 Market Street, San Francisco, CA 94105, USA"


def _wiersz_jpk_zakupu(conn: sqlite3.Connection, kpir_wpis_id: int) -> etree._Element:
    conn.row_factory = sqlite3.Row
    wiersz = jpk_pkpir._wiersz_pkpir(
        conn, None, conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (kpir_wpis_id,)).fetchone()
    )
    korzen = etree.Element("PKPIR")
    jpk_pkpir._wiersz(korzen, wiersz)
    element = korzen.find("PKPIRWiersz")
    assert element is not None
    return element


def _bez_adresu(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Faktura zapisana bez adresu dostawcy (sprzed tego pola): dziś usługa takiej nie przyjmie."""
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_adres = NULL WHERE id = ?", (faktura_id,))


def test_zakup_poza_ksef_numer_bez_prefiksu_idzie_do_jpk_z_krajem_i_adresem(cfg, conn):
    # Netto 500,00 zł, bez VAT obcego; import 23 % przy pełnym prawie: VAT nieodliczony 0, koszt 500,00 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_USA, adres_dostawcy=_ADRES_USA)

    koszt = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.kpir_wpis_id,)).fetchone()[0]
    assert Decimal(koszt) == Decimal("500.00")
    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    # Kod kraju i numer bez prefiksu: „123456789” nie jest dzielone na „12” i „3456789”.
    assert element.findtext("K_4A") == "US"
    assert element.findtext("K_4B") == "123456789"
    assert element.findtext("K_5A") == "Atlas Consulting Inc."
    assert element.findtext("K_5B") == _ADRES_USA


def test_zakup_poza_ksef_z_ue_ma_prefiks_kraju_i_nazwe_z_faktury(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURY[0], adres_dostawcy="Unit 4, Dublin 2, Irlandia")

    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    # Numer VAT UE „IE1234567FA”: K_4A „IE”, K_4B bez prefiksu „1234567FA”.
    assert element.findtext("K_4A") == "IE"
    assert element.findtext("K_4B") == "1234567FA"
    assert element.findtext("K_5A") == "Dostawca Alfa Ireland, Limited"
    assert element.findtext("K_5B") == "Unit 4, Dublin 2, Irlandia"


# Usługodawca z Grecji: numer VAT UE „EL123456789” (prefiks EL), a kod kraju w JPK_PKPiR to ISO „GR”. Dane syntetyczne.
_FAKTURA_GR = ("2026-10-05", "GR-2026/10", ("Hellas Services AE", "GR", "EL123456789"), "PLN", "500.00", None, None, None, None)
_ADRES_GR = "Ermou 10, 10563 Athens, Grecja"


def test_zakup_poza_ksef_z_grecji_ma_kod_iso_a_nie_prefiks_vat_ue(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_GR, adres_dostawcy=_ADRES_GR)

    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    # K_4A przyjmuje tylko kody z TKodKraju (GR), a „EL” to prefiks numeru VAT UE, więc nie może tu trafić.
    assert element.findtext("K_4A") == "GR"
    assert element.findtext("K_4B") == "123456789"
    assert element.findtext("K_5A") == "Hellas Services AE"
    assert element.findtext("K_5B") == _ADRES_GR


def test_zakup_poza_ksef_bez_adresu_odmawia_jpk_z_poleceniem(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_USA)
    _bez_adresu(conn, wynik.faktura_zakupu_id)

    with pytest.raises(VatJpkError) as blad:
        _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    assert blad.value.kod == "jpk.brak_adresu_kontrahenta"
    assert f"kpir zaksieguj adres-dostawcy --faktura {wynik.faktura_zakupu_id} --adres ADRES" in str(blad.value)


def test_uzupelniony_adres_dostawcy_odblokowuje_wiersz_jpk(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_USA)
    _bez_adresu(conn, wynik.faktura_zakupu_id)

    zakupy_zagraniczne.uzupelnij_adres_dostawcy(
        conn, kontekst=_kontekst(), faktura_id=wynik.faktura_zakupu_id, adres=_ADRES_USA
    )

    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    assert element.findtext("K_5B") == _ADRES_USA
    assert element.findtext("K_4B") == "123456789"


def test_adres_dostawcy_z_dokumentu_nie_jest_nadpisywany(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_USA, adres_dostawcy=_ADRES_USA)

    with pytest.raises(NieprawidloweDaneError, match="już adres"):
        zakupy_zagraniczne.uzupelnij_adres_dostawcy(
            conn, kontekst=_kontekst(), faktura_id=wynik.faktura_zakupu_id, adres="Inna 1, Miasto"
        )
    assert conn.execute(
        "SELECT sprzedawca_adres FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] == _ADRES_USA


def test_okno_faktur_zaznacza_brak_adresu_tylko_dla_faktury_spoza_ksef_bez_adresu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    bez_adresu = _dodaj(cfg, conn, _FAKTURA_USA)
    _bez_adresu(conn, bez_adresu.faktura_zakupu_id)
    z_adresem = _dodaj(
        cfg, conn, ("2026-10-06", "US-2026/11", ("Atlas Consulting Inc.", "US", "123456789"), "PLN", "500.00", None, None, None, None),
        adres_dostawcy=_ADRES_USA,
    )

    brak = {w.id: w.adres_dostawcy_brak for w in ksef_widok.faktury_zakupu_roku(conn, 2026)}
    assert brak == {bez_adresu.faktura_zakupu_id: True, z_adresem.faktura_zakupu_id: False}


def test_uzupelnienie_adresu_pustym_tekstem_to_odmowa_bez_zapisu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_USA)
    _bez_adresu(conn, wynik.faktura_zakupu_id)

    with pytest.raises(NieprawidloweDaneError, match="adres"):
        zakupy_zagraniczne.uzupelnij_adres_dostawcy(
            conn, kontekst=_kontekst(), faktura_id=wynik.faktura_zakupu_id, adres="   "
        )
    assert conn.execute(
        "SELECT sprzedawca_adres FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] is None


def _import_niemiec(cfg, conn, **zmiany):
    """Import usług od niemieckiego usługodawcy w PLN: netto 10 000,00 zł, stawka 23 % (ręcznie: 2 300,00 zł)."""
    dane = dict(
        numer_faktury="DE-BRAK-1",
        nazwa_dostawcy="Kleinunternehmer Beispiel",
        kraj_dostawcy="DE",
        nr_vat_dostawcy="BRAK",
        adres_dostawcy="Beispielweg 1, 10115 Berlin, Niemcy",
        data_wystawienia="2026-09-08",
        data_wykonania="2026-09-08",
        data_zaplaty="2026-09-08",
        waluta="PLN",
        kwota_netto="10000.00",
        odliczenie="pelne",
        stawka_vat="23",
        potwierdzam_art_28b=True,
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(cfg, conn, kontekst=_kontekst(), **dane)


def test_import_bez_potwierdzenia_miejsca_swiadczenia_odmawia_bez_zapisu(cfg, conn):
    # Art. 28b: program nie zgaduje, że usługa ma miejsce świadczenia w Polsce (np. hotel w Niemczech
    # nie jest importem usług w Polsce). Bez potwierdzenia nic nie wchodzi do rejestru ani do KPiR.
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="art. 28b"):
        zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
            cfg,
            conn,
            kontekst=_kontekst(),
            numer_faktury="DE-HOTEL-1",
            nazwa_dostawcy="Hotel Beispiel GmbH",
            kraj_dostawcy="DE",
            nr_vat_dostawcy="DE123456789",
            adres_dostawcy="Beispielweg 1, 10115 Berlin, Niemcy",
            data_wystawienia="2026-09-08",
            data_wykonania="2026-09-08",
            data_zaplaty="2026-09-08",
            waluta="PLN",
            kwota_netto="10000.00",
            odliczenie="pelne",
            stawka_vat="23",
        )
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0


def test_ue_usluga_bez_numeru_vat_wpisana_jako_brak_idzie_do_k_27_k_28(cfg, conn):
    # Usługodawca z UE bez numeru VAT UE (wpis BRAK) nie jest podatnikiem VAT UE: K_27/K_28, nie K_29/K_30.
    # Ręcznie: 10 000,00 zł × 23 % = 2 300,00 zł należnego; NrDostawcy w JPK to BRAK.
    oznacz_profil_vat(conn, status_vat="czynny")
    _import_niemiec(cfg, conn)
    assert [tuple(w) for w in conn.execute(
        "SELECT nr_kontrahenta, kod_kraju_tin, k_27, k_28, k_29, k_30 FROM rejestr_vat_import_uslug"
    ).fetchall()] == [("BRAK", None, "10000.00", "2300.00", None, None)]
    assert [tuple(w) for w in conn.execute(
        "SELECT dostawca_nr_vat, kraj_dostawcy FROM faktura_zakupu"
    ).fetchall()] == [("BRAK", "DE")]


def test_dwoch_uslugodawcow_bez_numeru_z_ta_sama_faktura_nie_koliduje(cfg, conn):
    # Wpis BRAK nie rozróżnia dostawców, więc technicznym numerem KSeF są kraj i nazwa po normalizacji. Dwie różne
    # firmy z fakturą 1/2026 idą do rejestru, a ta sama firma z tą samą fakturą (inna pisownia nazwy) to duplikat.
    # Dane fikcyjne: netto 10 000,00 zł, VAT 2 300,00 zł na każdy import.
    oznacz_profil_vat(conn, status_vat="czynny")
    _import_niemiec(cfg, conn, numer_faktury="1/2026", nazwa_dostawcy="Kleinunternehmer Alfa")
    _import_niemiec(cfg, conn, numer_faktury="1/2026", nazwa_dostawcy="Kleinunternehmer Beta")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 2

    with pytest.raises(NieprawidloweDaneError, match="jest już w programie"):
        _import_niemiec(cfg, conn, numer_faktury="1/2026", nazwa_dostawcy="KLEINUNTERNEHMER alfa.")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 2


def test_ue_usluga_bez_numeru_bez_wpisu_brak_to_odmowa_z_podpowiedzia(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="wpisz BRAK"):
        _import_niemiec(cfg, conn, nr_vat_dostawcy="")
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_import_z_wpisem_brak_idzie_do_jpk_pkpir_bez_k4_z_nazwa_i_adresem(cfg, conn):
    # Wpis BRAK nie jest numerem: JPK_PKPiR nie dostaje K_4A ani K_4B, a nazwa i adres idą z faktury zakupu.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, adres_dostawcy="Beispielweg 1, 10115 Berlin, Niemcy")

    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)

    assert element.find("K_4A") is None
    assert element.find("K_4B") is None
    assert element.findtext("K_5A") == "Kleinunternehmer Beispiel"
    assert element.findtext("K_5B") == "Beispielweg 1, 10115 Berlin, Niemcy"


_FAKTURA_USA_BRAK = ("2026-10-05", "US-BRAK/1", ("Atlas Consulting Inc.", "US", "BRAK"), "PLN", "500.00", None, None, None, None)
_FAKTURA_GR_BRAK = ("2026-10-05", "GR-BRAK/1", ("Hellas Services AE", "GR", "BRAK"), "PLN", "500.00", None, None, None, None)


def _kol5_kpir(conn: sqlite3.Connection, kpir_wpis_id: int) -> str:
    return conn.execute("SELECT kol5_id_podatkowy_kraj FROM kpir_wpis WHERE id = ?", (kpir_wpis_id,)).fetchone()[0]


def test_usluga_bez_numeru_z_kraju_spoza_ue_ma_w_kpir_sam_kod_kraju(cfg, conn):
    # Wpis BRAK z USA: kol. 5 KPiR to „US”, a nie „USBRAK”. JPK_PKPiR nie dostaje K_4A, bo numeru nie ma.
    # Dane syntetyczne: netto 500,00 zł, import 23 % przy pełnym prawie.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_USA_BRAK, adres_dostawcy=_ADRES_USA)

    assert _kol5_kpir(conn, wynik.kpir_wpis_id) == "US"
    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    assert element.findtext("K_4A") is None
    assert element.findtext("K_4B") is None
    assert element.findtext("K_5A") == "Atlas Consulting Inc."


def test_dostawca_z_niemiec_bez_numeru_ma_kod_kraju_a_z_numerem_numer_w_kpir(cfg, conn):
    # Wpis BRAK z Niemiec daje „DE” w kol. 5 KPiR, a dostawca z numerem VAT UE zostaje „DE123456789” jak dotąd.
    oznacz_profil_vat(conn, status_vat="czynny")
    bez_numeru = _import_niemiec(cfg, conn)
    assert _kol5_kpir(conn, bez_numeru.kpir_wpis_id) == "DE"

    z_numerem = _import_niemiec(cfg, conn, numer_faktury="DE-NUM-1", nr_vat_dostawcy="DE123456789")
    assert _kol5_kpir(conn, z_numerem.kpir_wpis_id) == "DE123456789"


def test_usluga_bez_numeru_z_grecji_ma_kod_gr_w_kpir_i_jpk(cfg, conn):
    # Kod ISO „GR”, a nie „EL”: EL to przedrostek numeru VAT UE. Wpis BRAK nie ma numeru, więc K_4A się nie wypisuje.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_GR_BRAK, adres_dostawcy=_ADRES_GR)

    assert _kol5_kpir(conn, wynik.kpir_wpis_id) == "GR"
    element = _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id)
    assert element.findtext("K_4A") is None
    assert element.findtext("K_5A") == "Hellas Services AE"


def test_grecja_z_numerem_ma_w_kpir_prefiks_vat_ue_a_w_jpk_kod_iso(cfg, conn):
    # KPiR zostawia numer z faktury („EL123456789”), JPK_PKPiR wypisuje K_4A „GR” i numer bez prefiksu.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _FAKTURA_GR, adres_dostawcy=_ADRES_GR)

    assert _kol5_kpir(conn, wynik.kpir_wpis_id) == "EL123456789"
    assert _wiersz_jpk_zakupu(conn, wynik.kpir_wpis_id).findtext("K_4A") == "GR"


@pytest.mark.parametrize("nr_vat", ["BRAK", "EL123456789"])
def test_kraj_el_zamiast_gr_odmawia_bez_zapisu(cfg, conn, nr_vat):
    # „EL” to przedrostek VAT UE, nie kod kraju: program nie wpisuje go do kol. 5 ani do JPK, tylko odmawia.
    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = ("2026-10-05", "GR-EL/1", ("Hellas Services AE", "EL", nr_vat), "PLN", "500.00", None, None, None, None)
    with pytest.raises(NieprawidloweDaneError, match="GR"):
        _dodaj(cfg, conn, faktura, adres_dostawcy=_ADRES_GR)
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_cli_import_bez_potwierdzenia_art_28b_to_odmowa_zdaniem(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(
        baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DA-0001", "--dostawca", "Dostawca Alfa Ireland, Limited",
        "--kraj", "IE", "--nr-vat", "IE1234567FA", "--adres-dostawcy", "Testowa 1, Dublin",
        "--data-wystawienia", "2026-09-08", "--data-wykonania", "2026-09-08", "--data-zaplaty", "2026-09-08",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne", "--stawka", "23",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "art. 28b" in wydruk
    assert "Traceback" not in wydruk


@pytest.mark.usefixtures("_zegar_2027")
def test_brak_remanentu_po_zapisie_faktury_cofa_koszt_i_rejestry(cfg, conn, monkeypatch):
    # Rok 2027 nie ma remanentu początkowego (fixture zakłada tylko 2026). Usługa zapisuje fakturę,
    # a `zaksieguj_fakture_zakupu` odmawia `kpir.remanent_wymagany` dopiero po zapisie. Wyjątek musi
    # cofnąć wszystko: bez tego zostałaby faktura bez KPiR i bez wierszy rejestru, a ponowne dodanie
    # odmówiłoby „jest już w programie". Ręcznie: 1000,00 EUR × 4,3000 = 4300,00 zł koszt; VAT 23 % = 989,00 zł.
    # Fikstura zapisuje remanent początkowy 2026 jako wiersz kpir_wpis, więc wiersze KPiR liczymy bez niego.
    # Przy usługodawcy bez wskazanego zwolnienia od 2027 usługa odmawia przed zapisem, więc podajemy `False`.
    oznacz_profil_vat(conn, status_vat="czynny")
    zapisana_przed_ksiegowaniem: list[int] = []
    ksieguj_oryginal = kpir_model.zaksieguj_fakture_zakupu

    def ksieguj_z_podgladem(conn_, faktura_id, **kwargs):
        zapisana_przed_ksiegowaniem.append(conn_.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0])
        return ksieguj_oryginal(conn_, faktura_id, **kwargs)

    monkeypatch.setattr(kpir_model, "zaksieguj_fakture_zakupu", ksieguj_z_podgladem)
    with pytest.raises(KpirError) as blad:
        _dodaj_z_datami(
            cfg, conn, wystawienia="2027-01-05", wykonania="2027-01-05", zaplaty="2027-01-05",
            numer="DA-2027-1", kurs_nbp="4,3000", tabela_nbp="1/A/NBP/2027",
            kurs_vat="4,3000", tabela_vat="1/A/NBP/2027", usluga_zwolniona=False,
        )
    assert blad.value.kod == "kpir.remanent_wymagany"
    # Zapis faktury był już w transakcji, gdy księgowanie odmówiło: bez tego test nie dowodzi cofnięcia.
    assert zapisana_przed_ksiegowaniem == [1]

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ <> 'remanent_poczatkowy'").fetchone()[0] == 0
    for tabela in ("rejestr_vat_import_uslug", "rejestr_vat_zakup"):
        assert conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] == 0, tabela


def test_import_uslug_w_okresie_ze_zlozonym_jpk_mowi_o_korekcie(cfg, conn):
    # Faktura usługi z 5.11.2026 (obowiązek w listopadzie), a JPK za 2026-11 już przyjęty. Zakup wpisuje się mimo to
    # (bez odmowy), a opis VAT mówi, że wpis dotrze do pliku dopiero korektą. Konto jdg w configu: program wysyła korektę
    # sam, więc zdanie podaje `jpk wyslij`. Ręcznie: 1000,00 zł netto × 23 % = 230,00 zł VAT.
    oznacz_profil_vat(conn, status_vat="czynny")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-11', '2026-12-20', 'przyjete', 'recznie')"
    )
    conn.commit()

    wynik = _dodaj(cfg, conn, ("2026-11-05", "DA-KOR-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    assert wynik.okres == "2026-11"
    assert "JPK za 2026-11 jest już złożony albo wysłany" in wynik.opis_vat
    assert "korektą ewidencji" in wynik.opis_vat
    assert "`jpk wyslij --okres 2026-11`" in wynik.opis_vat


def test_import_uslug_w_otwartym_okresie_nie_mowi_o_korekcie(cfg, conn):
    # Ten sam zakup w okresie bez złożonego JPK: opis VAT zostaje bez zdania o korekcie.
    oznacz_profil_vat(conn, status_vat="czynny")

    wynik = _dodaj(cfg, conn, ("2026-11-05", "DA-OTW-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    assert "korekt" not in wynik.opis_vat


def _korekta_importu(cfg, conn, faktura_id, **zmiany):
    dane = dict(
        numer="DA-NOTA-1",
        data_wystawienia=date(2026, 9, 20),
        data_otrzymania=date(2026, 9, 20),
        data_przyczyny=date(2026, 9, 8),
        przyczyna_korekty="pozostale",
        kwota_netto_roznicy="-200.00",
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_korekte_importu_uslug(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, **dane
    )


def test_nota_zmniejsza_import_uslug_w_kolumnach_k_i_koszcie(cfg, conn):
    # Import usług 1000,00 zł netto (IE, UE): K_29 1000,00, K_30 230,00 (23 %), pełne odliczenie. Nota -200,00 zł
    # otrzymana we wrześniu 2026 (ten sam miesiąc co faktura, przyczyna „pozostałe”). Ręcznie: 200,00 × 23 % = 46,00 zł.
    # Wynik: K_29 = 800,00, K_30 = 184,00, K_42 = 800,00, K_43 = 184,00, koszt w KPiR 800,00 zł netto.
    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _dodaj(cfg, conn, ("2026-09-08", "DA-1000", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    _korekta_importu(cfg, conn, faktura.faktura_zakupu_id, data_przyczyny=date(2026, 9, 8))

    sprzedaz = conn.execute("SELECT k_29, k_30 FROM rejestr_vat_import_uslug ORDER BY id").fetchall()
    zakup = conn.execute("SELECT k_42, k_43 FROM rejestr_vat_zakup ORDER BY id").fetchall()
    assert sum(Decimal(w[0]) for w in sprzedaz) == Decimal("800.00")
    assert sum(Decimal(w[1]) for w in sprzedaz) == Decimal("184.00")
    assert sum(Decimal(w[0]) for w in zakup) == Decimal("800.00")
    assert sum(Decimal(w[1]) for w in zakup) == Decimal("184.00")
    assert _koszty_kpir(conn, "2026-09") == Decimal("800.00")


def test_nota_z_przyczyna_w_innym_miesiacu_ksieguje_kpir_w_miesiacu_otrzymania(cfg, conn):
    # Import 1000,00 zł netto z sierpnia 2026 (obowiązek w sierpniu). We wrześniu inny koszt 500,00 zł, więc nota -200,00 zł
    # ma co odjąć. Nota z przyczyną z sierpnia, otrzymana we wrześniu, przyczyna „pozostałe”: VAT ujemny idzie do sierpnia,
    # a wpis KPiR noty do miesiąca otrzymania (wrzesień). Ręcznie: sierpień 1000,00 zł, wrzesień 500,00 − 200,00 = 300,00 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _dodaj(
        cfg, conn, ("2026-08-10", "DA-SIERP", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00")
    )
    _dodaj(cfg, conn, ("2026-09-08", "DA-WRZ", _DOSTAWCA_A, "PLN", "500.00", None, None, "500.00", "115.00"))

    _korekta_importu(
        cfg, conn, faktura.faktura_zakupu_id,
        data_wystawienia=date(2026, 9, 15),
        data_otrzymania=date(2026, 9, 15),
        data_przyczyny=date(2026, 8, 20),
    )

    assert _koszty_kpir(conn, "2026-08") == Decimal("1000.00")
    assert _koszty_kpir(conn, "2026-09") == Decimal("300.00")
    vat_sierpien = [Decimal(w[0]) for w in conn.execute(
        "SELECT k_30 FROM rejestr_vat_import_uslug WHERE okres = '2026-08' ORDER BY id").fetchall()]
    assert sum(vat_sierpien) == Decimal("184.00")


def test_nota_z_dodatnia_roznica_to_odmowa_bez_zapisu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _dodaj(cfg, conn, ("2026-09-08", "DA-DOD", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    with pytest.raises(NieprawidloweDaneError, match="ujemna"):
        _korekta_importu(cfg, conn, faktura.faktura_zakupu_id, kwota_netto_roznicy="200.00")

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 1


def test_adapter_korekty_importu_ma_wszystkie_argumenty_nazwane():
    # Adapter wołany z okna, strony i CLI: `*, kontekst` jak u reszty adapterów zapisu (okno zawsze przekazuje kontekst).
    import inspect

    from eliczydlo.klienci import polecenia

    parametry = list(inspect.signature(polecenia.korekta_importu_uslug_zagranicznego).parameters.values())
    assert [p.name for p in parametry[:2]] == ["cfg", "conn"]
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in parametry[2:])
    assert all(p.default is inspect.Parameter.empty for p in parametry[2:]), "bez wartości domyślnych"


def test_adapter_korekty_importu_odmawia_zla_date_bez_zapisu(cfg, conn):
    from eliczydlo.klienci import polecenia

    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _dodaj(cfg, conn, ("2026-09-08", "DA-ADAPTER-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    with pytest.raises(NieprawidloweDaneError, match="RRRR-MM-DD"):
        polecenia.korekta_importu_uslug_zagranicznego(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=faktura.faktura_zakupu_id,
            numer="DA-NOTA-ZLA",
            data_wystawienia="2026-13-40",
            data_otrzymania="2026-09-20",
            data_przyczyny="2026-09-08",
            przyczyna_korekty="pozostale",
            kwota_netto_roznicy="-200,00",
        )

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 1
    assert _koszty_kpir(conn, "2026-09") == Decimal("1000.00")


def test_cli_korekty_importu_uslug_zapisuje_note_i_koszt_800(cfg, tmp_path, capsys):
    # Import 1000,00 zł netto z 8.09.2026, nota -200,00 zł otrzymana tego dnia, przyczyna „pozostałe”. Ręcznie: koszt
    # KPiR 1000,00 − 200,00 = 800,00 zł, nota ma netto −200,00 zł w bazie.
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    oznacz_profil_vat(baza, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    wynik = _dodaj(cfg, baza, ("2026-09-08", "DA-CLI-NOTA", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    baza.commit()
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "rejestr-vat", "import-uslug-korekta",
        "--faktura", str(wynik.faktura_zakupu_id),
        "--numer", "DA-NOTA-CLI",
        "--data-wystawienia", "2026-09-20",
        "--data-otrzymania", "2026-09-20",
        "--data-przyczyny", "2026-09-08",
        "--przyczyna", "pozostale",
        "--kwota-roznicy=-200,00",
    ])

    assert kod == 0
    baza = db.polacz(sciezka_bazy)
    try:
        assert baza.execute(
            "SELECT netto FROM faktura_zakupu WHERE koryguje_faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
        ).fetchone() == ("-200.00",)
        assert _koszty_kpir(baza, "2026-09") == Decimal("800.00")
    finally:
        baza.close()


def test_zakup_w_zamknietym_miesiacu_kpir_jest_odmawiany_bez_wierszy(cfg, conn):
    # Wystawienie i obowiązek 8.09.2026, miesiąc KPiR 2026-09 zamknięty. Miesiąc KPiR to miesiąc wystawienia,
    # więc bramka miesiąca odmawia przed wpisem KPiR, a zapis faktury w tej samej transakcji się cofa.
    oznacz_profil_vat(conn, status_vat="czynny")
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) VALUES ('2026-09', 'test', 1)"
    )
    conn.commit()

    with pytest.raises(KpirError) as blad:
        _dodaj(cfg, conn, ("2026-09-08", "DA-ZAMK-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE numer_faktury = 'DA-ZAMK-1'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0
def test_wycofanie_importu_uslug_i_ponowny_wpis_pod_tym_samym_numerem(cfg, conn):
    """Import usług netto 1000,00 zł z pomyłką (DE-BRAK-1, 08.09.2026), wycofanie tego samego dnia, ponowny wpis
    tego samego numeru z netto 100,00 zł. Ręcznie: VAT 23 % od 100,00 zł = 23,00 zł; KPiR wrzesień:
    1000,00 zł koszt, minus 1000,00 zł storno, plus 100,00 zł nowy koszt = 100,00 zł.
    JPK za wrzesień ma K_27/K_28 tylko z nowego wpisu, a stary wiersz rejestru ma znacznik wycofania."""
    oznacz_profil_vat(conn, status_vat="czynny")
    pierwszy = _import_niemiec(cfg, conn, kwota_netto="1000.00")
    uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=pierwszy.faktura_zakupu_id,
        data_storna="2026-09-08",
        powod="Pomyłka w kwocie netto",
        rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
    )
    _import_niemiec(cfg, conn, kwota_netto="100.00")

    assert [tuple(w) for w in conn.execute(
        "SELECT k_27, k_28, anulowany_powod IS NOT NULL FROM rejestr_vat_import_uslug ORDER BY id"
    ).fetchall()] == [("1000.00", "230.00", 1), ("100.00", "23.00", 0)]
    wynik = _jpk(conn, cfg, "2026-09")
    assert [(w["K_27"], w["K_28"]) for w in _wiersze_xml(wynik.xml_bytes, "SprzedazWiersz")
            if w["DowodSprzedazy"] == "DE-BRAK-1"] == [("100.00", "23.00")]
    assert _koszty_kpir(conn, "2026-09") == Decimal("100.00")


def test_wycofanie_importu_bez_daty_obowiazku_bierze_miesiac_z_wiersza_rejestru(cfg, conn):
    """Import usług netto 10 000,00 zł z 08.09.2026 bez daty obowiązku w fakturze (pusta po zapisie). Wycofanie
    przechodzi, a miesiąc i rok VAT biorą się z okresu wiersza `rejestr_vat_import_uslug`: 2026-09."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-BRAK-2")
    conn.execute("UPDATE faktura_zakupu SET data_obowiazku = NULL WHERE id = ?", (wynik.faktura_zakupu_id,))

    komunikat = uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        data_storna="2026-09-08",
        powod="Pomyłka w dacie",
        rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
    )

    assert "za 2026-09" in komunikat
    assert "import usług" in komunikat
    assert tuple(conn.execute(
        "SELECT anulowany_powod IS NOT NULL FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?",
        (wynik.faktura_zakupu_id,),
    ).fetchone()) == (1,)


@pytest.fixture
def _zegar_grudzien_2026(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dziś 20.12.2026: zmiana prawa po miesiącu importu i jej korekta KPiR nie zależą od dnia uruchomienia testu."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 12, 20, 10, 0, tzinfo=UTC))


def _przychody_kpir(conn: sqlite3.Connection, miesiac: str) -> Decimal:
    return sum(
        (Decimal(w[0]) for w in conn.execute(
            "SELECT kol10_pozostale_przychody FROM kpir_wpis WHERE miesiac = ?", (miesiac,)
        ).fetchall()),
        Decimal("0"),
    )


def _krotki(conn: sqlite3.Connection, sql: str) -> list[tuple]:
    """Wiersze jako krotki: usługa ustawia `sqlite3.Row` na wspólnym połączeniu."""
    return [tuple(w) for w in conn.execute(sql).fetchall()]


def _wycofaj_import(cfg, conn, faktura_id, *, data="2026-09-08", powod="Pomyłka w odliczeniu"):
    return uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, data_storna=data, powod=powod,
        rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
    )


def _zmien_na_pelne(cfg, conn, faktura_id):
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id,
        odliczenie="pelne", rodzaj_zmiany="poprawa_bledu",
    )


@pytest.mark.usefixtures("_zegar_grudzien_2026")
def test_wycofanie_po_zmianie_brak_na_pelne_w_tym_samym_miesiacu_zostawia_zero(cfg, conn):
    """Import usług netto 1000,00 zł z odliczeniem „brak” (VAT 230,00 zł wchodzi do kosztu: koszt 1230,00 zł), zmieniony
    na „pełne” (korekta -230,00 zł w tym samym miesiącu, koszty 1000,00 zł) i wycofany w tym miesiącu. Ręcznie:
    korekta wraca do kosztu +230,00 zł, potem storno zdejmuje 1230,00 zł, więc przychód 0,00 zł i koszty 0,00 zł.
    Przed poprawką storno szedło pierwsze: zdejmowało 1000,00 zł (koszty miesiąca), zostawało 230,00 zł przychodu
    i 230,00 zł kosztu, bo korekta dodawała VAT z powrotem."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-ODL-A", kwota_netto="1000.00", odliczenie="brak")
    assert _koszty_kpir(conn, "2026-09") == Decimal("1230.00")
    _zmien_na_pelne(cfg, conn, wynik.faktura_zakupu_id)
    assert _koszty_kpir(conn, "2026-09") == Decimal("1000.00")

    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id, data="2026-09-20")

    assert _przychody_kpir(conn, "2026-09") == Decimal("0")
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


@pytest.mark.usefixtures("_zegar_grudzien_2026")
def test_wycofanie_po_zmianie_pelne_na_brak_w_tym_samym_miesiacu_zostawia_zero(cfg, conn):
    """Odwrotność: „pełne” (koszt 1000,00 zł) zmienione na „brak” (korekta +230,00 zł, koszt 1230,00 zł) i wycofane
    w tym miesiącu. Ręcznie: 0,00 zł przychodu i 0,00 zł kosztów. Ten przypadek przechodzi też przed poprawką (storno
    1000,00 zł mieści się w kosztach miesiąca 1230,00 zł), więc pilnuje, że poprawka go nie psuje."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-ODL-B", kwota_netto="1000.00", odliczenie="pelne")
    assert _koszty_kpir(conn, "2026-09") == Decimal("1000.00")
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="brak", rodzaj_zmiany="poprawa_bledu",
    )
    assert _koszty_kpir(conn, "2026-09") == Decimal("1230.00")

    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id, data="2026-09-20")

    assert _przychody_kpir(conn, "2026-09") == Decimal("0")
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")


@pytest.mark.usefixtures("_zegar_grudzien_2026")
def test_wycofanie_w_innym_miesiacu_po_zmianie_nie_zostawia_kosztu_w_miesiacu_storna(cfg, conn):
    """Import 1000,00 zł „brak” w 2026-09 (koszt 1230,00 zł), zmieniony na „pełne” w tym samym miesiącu (koszty 1000,00 zł),
    wycofany 5.10.2026, gdy październik nie ma żadnych kosztów. Ręcznie: storno zdejmuje 1000,00 zł do przychodu
    października, więc kol. 10 października to 1000,00 zł, a koszty 0,00 zł. Przed poprawką storno szedło przed korektą:
    przychód 1230,00 zł i koszt 230,00 zł w październiku."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-ODL-C", kwota_netto="1000.00", odliczenie="brak")
    _zmien_na_pelne(cfg, conn, wynik.faktura_zakupu_id)

    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id, data="2026-10-05")

    assert _przychody_kpir(conn, "2026-10") == Decimal("1000.00")
    assert _koszty_kpir(conn, "2026-10") == Decimal("0")


def test_storno_importu_uslug_w_kpir_nie_nazywa_go_dostawa(cfg, conn):
    """Kol. 8 storna importu usług mówi „import usług wycofany”, a nie „dostawa” ani „art. 17”."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-NAZ-1", kwota_netto="1000.00")
    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id)

    opis = conn.execute("SELECT kol8_opis FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL").fetchone()[0]
    assert opis.endswith(": import usług wycofany")
    assert "dostaw" not in opis and "art. 17" not in opis


def test_odmowa_wycofania_importu_nie_nazywa_go_dostawa(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-NAZ-2", kwota_netto="1000.00")

    with pytest.raises(NieprawidloweDaneError, match="Podaj powód wycofania zakupu") as blad:
        _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id, powod="   ")

    assert "dostaw" not in str(blad.value)
    assert _krotki(conn, "SELECT anulowany_powod FROM faktura_zakupu") == [(None,)]


def test_wycofanie_importu_z_rodzajem_dostawy_odmawia_przed_zapisem(cfg, conn):
    """Pomyłka rodzaju: import usług podany jako dostawa z art. 17. Odmowa przed zapisem wskazuje polecenie importu,
    a wiersz rejestru, faktura i KPiR zostają bez zmian. Przed poprawką usługa nie przyjmowała rodzaju (TypeError)."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-ROD-1", kwota_netto="1000.00")

    with pytest.raises(NieprawidloweDaneError, match="import-uslug-anuluj") as blad:
        uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id,
            data_storna="2026-09-08", powod="pomyłka", rodzaj=uslugi_rejestr_vat.RODZAJ_DOSTAWA_ART17,
        )

    assert blad.value.kod == "rejestr_vat.rodzaj_wycofania"
    # N3: odmowa mówi, którego przycisku i której sekcji użyć, nie tylko podaje polecenie.
    assert "w oknie przyciskiem „Wycofaj import usług…”" in str(blad.value)
    assert "w sekcji „Wycofanie importu usług”" in str(blad.value)
    assert _krotki(conn, "SELECT anulowany_powod FROM rejestr_vat_import_uslug") == [(None,)]
    assert _krotki(conn, "SELECT anulowany_powod FROM faktura_zakupu") == [(None,)]
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL").fetchone()[0] == 0


def test_wycofanie_faktury_z_ksef_odmawia_bez_zapisu(cfg, conn):
    """Faktura z KSeF nie jest zakupem spoza KSeF: wycofanie odmawia, a wiersz rejestru zostaje bez znacznika."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-KSEF-1", kwota_netto="1000.00")
    conn.execute("UPDATE faktura_zakupu SET zrodlo = 'ksef' WHERE id = ?", (wynik.faktura_zakupu_id,))

    with pytest.raises(NieprawidloweDaneError, match="nie jest dostawą z art. 17") as blad:
        _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id)

    assert blad.value.kod == "rejestr_vat.dostawa_art17_anulowanie"
    assert _krotki(conn, "SELECT anulowany_powod FROM rejestr_vat_import_uslug") == [(None,)]


@pytest.mark.usefixtures("_zegar_grudzien_2026")
def test_wycofanie_importu_nieczynnego_w_zamknietym_miesiacu_mowi_o_vat_9m(cfg, conn):
    """Podatnik nieczynny nie ma wiersza rejestru ani JPK, więc zamknięty miesiąc odmawia ze wskazaniem VAT-9M, a nie
    korekty JPK, którego nie składa. Ręcznie: import 1000,00 zł netto, VAT 230,00 zł (VAT-9M za wrzesień)."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-NIE-1", kwota_netto="1000.00", odliczenie="brak")
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-09')")

    with pytest.raises(NieprawidloweDaneError, match="VAT-9M") as blad:
        _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id, data="2026-10-05")

    assert "JPK" not in str(blad.value)
    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert _krotki(conn, "SELECT anulowany_powod FROM faktura_zakupu") == [(None,)]


@pytest.mark.usefixtures("_zegar_grudzien_2026")
def test_wycofanie_importu_nieczynnego_mowi_o_vat_9m_bez_wiersza_i_jpk(cfg, conn):
    """Import nieczynnego bez wiersza rejestru: komunikat wskazuje korektę VAT-9M za miesiąc obowiązku, nie JPK, i nie
    obiecuje oznaczenia wierszy, których nie ma."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-NIE-2", kwota_netto="1000.00", odliczenie="brak")

    komunikat = _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id, data="2026-09-08")

    assert "VAT-9M" in komunikat
    assert "JPK" not in komunikat
    assert "oznaczone" not in komunikat
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0


def test_teka_nie_liczy_wycofanego_importu_w_brakach_rejestru(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-TEK-1", kwota_netto="1000.00")
    # Import usług jest w CSV rejestru (sprzedaż K_27–K_30), więc teka nie wymienia go jako braku, ani przed
    # wycofaniem, ani po nim. Wycofanie nie może też zostawić wpisu, więc asercja po wycofaniu pozostaje.
    assert not any("import usług" in b for b in uslugi_teka._braki_rejestru(conn, "2026-09"))

    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id)

    assert not any("import usług" in b for b in uslugi_teka._braki_rejestru(conn, "2026-09"))


def test_korekty_vat_nie_licza_wycofanego_importu(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-KOR-1", kwota_netto="1000.00")
    assert korekty_vat._jest_importem_uslug(conn, wynik.faktura_zakupu_id) is True

    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id)

    assert korekty_vat._jest_importem_uslug(conn, wynik.faktura_zakupu_id) is False


def test_zawieszenie_nie_liczy_wycofanego_importu_jako_zdarzenia_vat(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-ZAW-1", kwota_netto="1000.00")
    assert podatki_profil._zdarzenie_vat_w_zawieszeniu(conn, "2026-09", date(2026, 1, 1))[0] is True

    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id)

    assert podatki_profil._zdarzenie_vat_w_zawieszeniu(conn, "2026-09", date(2026, 1, 1))[0] is False


def test_ustaw_odliczenie_importu_odmawia_dla_wycofanego_wiersza(cfg, conn):
    """Niskopoziomowe `import_uslug.ustaw_odliczenie`: wycofany wiersz nie jest już wierszem do zmiany, więc odmowa bez zapisu.
    Strażnik filtra `anulowany_powod` w tym odczycie: bez niego funkcja zmieniłaby prawo na wycofanym wierszu."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _import_niemiec(cfg, conn, numer_faktury="DE-USTAW-1", kwota_netto="1000.00")
    _wycofaj_import(cfg, conn, wynik.faktura_zakupu_id)

    with pytest.raises(NieprawidloweDaneError, match="nie ma wiersza importu usług") as blad:
        import_uslug.ustaw_odliczenie(
            conn, faktura_zakupu_id=wynik.faktura_zakupu_id, prawo_do_odliczenia="brak",
            proporcja=None, podstawa_czesciowego=None,
        )

    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    assert _krotki(conn, "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup") == [("pelne", "230.00")]


@pytest.mark.usefixtures("_zegar_2027")
def test_wycofanie_uslugi_zwolnionej_w_zamknietym_miesiacu_obowiazku_odmawia(cfg, conn):
    """Import usługi zwolnionej u usługodawcy (od 2027) nie ma wiersza rejestru ani podatku, ale miesiąc obowiązku
    zamknięty też odmawia: wycofanie nie zapisuje nic i nie wskazuje VAT-9M, bo tego podatku nie ma. Ręcznie: netto
    500,00 zł, obowiązek 4.01.2027, miesiąc 2027-01 zamknięty, storno w lutym (otwarty). Koszt 500,00 zł zostaje
    w styczniu. Przed poprawką kontrola miesiąca działała tylko przy wierszu lub podatku, więc wycofanie przechodziło."""
    _remanent_2027(conn)
    wynik = _dodaj_z_datami(
        cfg, conn, wystawienia="2027-01-04", wykonania="2027-01-04", zaplaty="2027-01-04",
        numer="DA-FIN-2", waluta="PLN", netto="500.00", usluga_zwolniona=True,
    )
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2027-01')")
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="zamknięty") as blad:
        uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id,
            data_storna="2027-02-03", powod="pomyłka", rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
        )

    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert "VAT-9M" not in str(blad.value)
    assert conn.execute("SELECT anulowany_powod FROM faktura_zakupu").fetchone()[0] is None
    assert _koszty_kpir(conn, "2027-01") == Decimal("500.00")
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL").fetchone()[0] == 0


def test_nota_na_wycofany_import_to_odmowa_bez_zapisu(cfg, conn):
    """Import 10 000,00 zł netto z 8.09.2026 wycofany przez wycofanie importu usług (pomyłka w kwocie), potem nota
    -200,00 zł na ten sam import. Wycofanie zapisuje storno KPiR (`storno_faktury_zakupu_id`), a nie znacznik na wierszu
    rejestru, więc nota jest odrzucona przed zapisem: w bazie nie powstaje ani wiersz faktury noty, ani wpis KPiR, a storno
    jest jedynym wpisem KPiR tej faktury. Ręcznie: nota -200,00 zł na wycofany import dawałaby koszt do odkręcenia."""
    oznacz_profil_vat(conn, status_vat="czynny")
    pierwotna = _import_niemiec(cfg, conn, kwota_netto="10000.00")
    uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=pierwotna.faktura_zakupu_id,
        data_storna="2026-09-08",
        powod="Pomyłka w kwocie netto",
        rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
    )
    faktur_przed = conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0]
    wpisow_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        _korekta_importu(cfg, conn, pierwotna.faktura_zakupu_id, kwota_netto_roznicy="-200.00")

    assert blad.value.kod == "rejestr_vat.korekta_importu_wycofana"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == faktur_przed
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == wpisow_przed
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE storno_faktury_zakupu_id = ?", (pierwotna.faktura_zakupu_id,)
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT anulowany_powod IS NOT NULL FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?",
        (pierwotna.faktura_zakupu_id,),
    ).fetchone()[0] == 1


def test_nota_na_import_wycofany_bez_storna_kpir_to_odmowa_bez_zapisu(cfg, conn):
    """Import 10 000,00 zł netto z 8.09.2026 wycofany samą kolumną wycofania rejestru (`towar_art17.anuluj_dostawe`),
    bez storna w KPiR: wiersz rejestru ma znacznik `anulowany_powod`, a KPiR zostaje bez zmian. Nota -200,00 zł na ten
    import jest odrzucona przed zapisem, bo znacznik wycofania jest sygnałem, który program zapisuje dla importu usług.
    Ręcznie: 10 000,00 zł netto, nie ma wpisu storna, więc KPiR ma jeden wpis faktury zakupu, a nota nie powstaje."""
    from eliczydlo.rejestr_vat import towar_art17

    oznacz_profil_vat(conn, status_vat="czynny")
    pierwotna = _import_niemiec(cfg, conn, kwota_netto="10000.00")
    towar_art17.anuluj_dostawe(
        conn, faktura_zakupu_id=pierwotna.faktura_zakupu_id, powod="Pomyłka w kwocie netto", data=date(2026, 9, 8)
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE storno_faktury_zakupu_id = ?", (pierwotna.faktura_zakupu_id,)
    ).fetchone()[0] == 0
    faktur_przed = conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0]
    wpisow_przed = conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        _korekta_importu(cfg, conn, pierwotna.faktura_zakupu_id, kwota_netto_roznicy="-200.00")

    assert blad.value.kod == "rejestr_vat.korekta_importu_wycofana"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == faktur_przed
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == wpisow_przed


def test_eksport_sprzedaz_ma_import_uslug_ue_jak_jpk(cfg, conn, tmp_path):
    """Import usług UE 1000,00 zł netto, VAT 230,00 zł (23 %), pełne odliczenie, ten sam miesiąc. Ręcznie: 1000 + 230.
    Eksport sprzedaży CSV ma wiersz z K_29 = 1000.00 i K_30 = 230.00, tak jak JPK; nagłówek ma K_25–K_32."""
    import csv

    from eliczydlo.rejestr_vat import eksport as rv_eksport

    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, ("2026-09-08", "DA-CSV-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        czytnik = csv.DictReader(f)
        wiersze = list(czytnik)

    assert all(f"k_{n}" in czytnik.fieldnames for n in range(25, 33))
    importy = [w for w in wiersze if w["k_29"]]
    assert [(w["k_29"], w["k_30"]) for w in importy] == [("1000.00", "230.00")]


def test_eksport_sprzedaz_pomija_wycofany_import_uslug(cfg, conn, tmp_path):
    """Import usług UE wycofany (pomyłka w kwocie): wycofany wiersz rejestru nie wchodzi do CSV sprzedaży, tak jak do JPK."""
    import csv

    from eliczydlo.rejestr_vat import eksport as rv_eksport

    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, ("2026-09-08", "DA-CSV-2", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        data_storna="2026-09-08",
        powod="Pomyłka w kwocie netto",
        rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
    )

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))

    assert [w for w in wiersze if w["k_29"]] == []


def test_eksport_roku_bierze_lata_z_importu_usług_bez_wycofanych(cfg, conn):
    """Import usług UE z 8.09.2026 jest jedynym wpisem rejestru w tym roku. Eksport sprzedaży musi wygenerować plik za
    2026, bo import idzie do JPK tego roku. Wycofany import w innym roku (2025) nie tworzy pliku za 2025."""
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, ("2026-09-08", "DA-LATA-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    pliki = uslugi_rejestr_vat.eksportuj_sprzedaz(cfg, conn)

    assert [p.name for p in pliki] == ["rejestr-vat-sprzedaz-2026.csv"]


def test_csv_zakupu_ma_k42_k43_importu_uslug_jak_jpk(cfg, conn, tmp_path):
    """Import usług UE 1000,00 zł netto, VAT 230,00 zł, pełne odliczenie, miesiąc 2026-09. Ręcznie: K_42 = 1000,00 i
    K_43 = 230,00. JPK za 2026-09 i wiersze CSV zakupu za ten miesiąc muszą dać tę samą sumę K_42 i K_43."""
    import csv
    from decimal import Decimal

    from eliczydlo.rejestr_vat import eksport as rv_eksport

    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, ("2026-09-08", "DA-CSV-ZAKUP-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    dane = jpk_dane.zbierz(conn, "2026-09")
    k42_jpk = sum((w.kwoty.get("k_42", Decimal("0")) for w in dane.zakup), Decimal("0"))
    k43_jpk = sum((w.kwoty.get("k_43", Decimal("0")) for w in dane.zakup), Decimal("0"))

    sciezka = rv_eksport.eksportuj_zakup_okres(conn, "2026-09", tmp_path / "zakup.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = [w for w in csv.DictReader(f) if w["dowod_zakupu"] == "DA-CSV-ZAKUP-1"]
    k42_csv = sum((Decimal(w["k_42"]) for w in wiersze if w["k_42"]), Decimal("0"))
    k43_csv = sum((Decimal(w["k_43"]) for w in wiersze if w["k_43"]), Decimal("0"))

    assert (k42_csv, k43_csv) == (Decimal("1000.00"), Decimal("230.00"))
    assert (k42_csv, k43_csv) == (k42_jpk, k43_jpk)


def test_naglowek_csv_sprzedazy_ma_k25_do_k32_i_import_ue_w_k29_k30(cfg, conn, tmp_path):
    """Golden naglowka: CSV sprzedazy konczy sie na k_25..k_32 (osiem kolumn ponad poprzedni naglowek). Import usług
    z Irlandii (kraj UE, `KRAJE_UE`) 1000,00 zł netto, VAT 230,00 zł, idzie do K_29 = 1000.00 i K_30 = 230.00 (ręcznie:
    23 % z 1000,00 = 230,00), K_27 i K_28 puste."""
    import csv

    from eliczydlo.rejestr_vat import eksport as rv_eksport

    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, ("2026-09-08", "DA-GOLDEN-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        czytnik = csv.DictReader(f)
        wiersze = [w for w in czytnik if w["dowod_sprzedazy"] == "DA-GOLDEN-1"]

    assert czytnik.fieldnames[-8:] == [f"k_{n}" for n in range(25, 33)]
    assert len(wiersze) == 1
    assert (wiersze[0]["k_27"], wiersze[0]["k_28"]) == ("", "")
    assert (wiersze[0]["k_29"], wiersze[0]["k_30"]) == ("1000.00", "230.00")


def test_wycofanie_importu_z_zywa_nota_to_odmowa_bez_zapisu(cfg, conn):
    """Import UE 1000,00 zł netto, VAT 230,00 zł (23 %), pełne odliczenie. Nota −200,00 zł: K_29 = −200,00, K_30 = −46,00
    (ręcznie: 23 % z 200,00). Wycofanie pierwotnej przy żywej nocie zostawiłoby samą notę w rejestrze i w JPK,
    więc program odmawia przed zapisem i nic nie zmienia w bazie."""
    oznacz_profil_vat(conn, status_vat="czynny")
    pierwotna = _dodaj(cfg, conn, ("2026-09-08", "DA-1000-N", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    _korekta_importu(cfg, conn, pierwotna.faktura_zakupu_id, data_przyczyny=date(2026, 9, 8))
    faktur_przed = conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0]
    wierszy_przed = conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=pierwotna.faktura_zakupu_id,
            data_storna="2026-09-20", powod="pomyłka w kwocie", rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
        )

    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == faktur_przed
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == wierszy_przed
    assert conn.execute(
        "SELECT anulowany_powod FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?", (pierwotna.faktura_zakupu_id,)
    ).fetchone()[0] is None


def test_wycofana_nota_nie_wchodzi_do_sumy_not(cfg, conn):
    """Import UE 1000,00 zł netto, VAT 230,00 zł. Nota omyłkowa −1000,00 zł, wycofana. Potem poprawna −200,00 zł.
    Ręcznie: po poprawnej nocie zostaje 800,00 zł netto i 184,00 zł VAT (23 % z 800,00), czyli K_29 = 800,00,
    K_30 = 184,00, koszt 800,00 zł. Wycofana nota (−1000,00) nie może zabrać kwoty z sumy, bo wtedy poprawna nota
    dostaje odmowę „zostało 0,00 zł"."""
    oznacz_profil_vat(conn, status_vat="czynny")
    pierwotna = _dodaj(cfg, conn, ("2026-09-08", "DA-1000-W", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    omylkowa = _korekta_importu(cfg, conn, pierwotna.faktura_zakupu_id, numer="DA-NOTA-OMYLKA", kwota_netto_roznicy="-1000.00")
    _wycofaj_import(cfg, conn, omylkowa.faktura_zakupu_id, powod="omyłkowa kwota noty")

    _korekta_importu(cfg, conn, pierwotna.faktura_zakupu_id, numer="DA-NOTA-POPRAWNA", kwota_netto_roznicy="-200.00")

    k29 = conn.execute("SELECT SUM(CAST(k_29 AS REAL)) FROM rejestr_vat_import_uslug WHERE anulowany_powod IS NULL").fetchone()[0]
    assert Decimal(str(round(k29, 2))) == Decimal("800.00")


def test_zmiana_odliczenia_pierwotnej_z_zywa_nota_to_odmowa(cfg, conn):
    """Import UE 1000,00 zł netto, VAT 230,00 zł, pełne odliczenie. Nota −200,00 zł: K_43 noty = −46,00 (23 % z 200,00).
    Zmiana prawa pierwotnej na „brak” zabrałaby K_43 pierwotnej, a nota zostałaby z K_43 = −46,00. Koszt KPiR byłby
    1000 + 230 − 200 = 1030,00 zamiast 984,00 zł. Program odmawia przed zapisem, bo nie przelicza kwot not."""
    oznacz_profil_vat(conn, status_vat="czynny")
    pierwotna = _dodaj(cfg, conn, ("2026-09-08", "DA-1000-O", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    _korekta_importu(cfg, conn, pierwotna.faktura_zakupu_id, data_przyczyny=date(2026, 9, 8))
    zakup_przed = conn.execute("SELECT k_42, k_43, prawo_do_odliczenia FROM rejestr_vat_zakup ORDER BY id").fetchall()

    with pytest.raises(NieprawidloweDaneError):
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=pierwotna.faktura_zakupu_id,
            odliczenie="brak", rodzaj_zmiany="poprawa_bledu",
        )

    assert conn.execute("SELECT k_42, k_43, prawo_do_odliczenia FROM rejestr_vat_zakup ORDER BY id").fetchall() == zakup_przed


def test_nota_po_zamknietym_miesiacu_mowi_o_poprawie_w_pit_w_opisie_wpisu(cfg, conn):
    """Import PLN 1000,00 zł netto w sierpniu 2026, sierpień zamknięty. Nota −200,00 zł otrzymana we wrześniu, przyczyna
    „pozostałe”, data przyczyny 8.08.2026. Wpis noty stoi we wrześniu, więc opis musi mówić o poprawie kosztu w PIT za
    sierpień: 200,00 zł (ręcznie: wartość noty bez znaku). Bez tego zdania wrzesień pokazuje „0,00 zł” bez wyjaśnienia."""
    oznacz_profil_vat(conn, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    faktura = _dodaj(cfg, conn, ("2026-08-08", "PL-IMP-08", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    _korekta_importu(
        cfg, conn, faktura.faktura_zakupu_id,
        data_przyczyny=date(2026, 8, 8), data_otrzymania=date(2026, 9, 20), data_wystawienia=date(2026, 9, 20),
        kwota_netto_roznicy="-200.00",
    )

    opis = conn.execute(
        "SELECT kol8_opis FROM kpir_wpis WHERE miesiac = '2026-09' AND zrodlo_typ = 'faktura_zakupu' "
        "AND storno_faktury_zakupu_id IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert "200,00 zł" in opis
    assert "do poprawy w PIT za 2026-08" in opis


def test_wynik_noty_po_zamknietym_miesiacu_niesie_zdanie_o_poprawie_kosztu(cfg, conn):
    """Ta sama scena co w teście opisu: import PLN 1000,00 zł w sierpniu 2026 (zamknięty), nota −200,00 zł we wrześniu.
    Wynik noty ma `koszt_opis` ze zdaniem o poprawie kosztu za 2026-08 w rozliczeniu PIT (200,00 zł, ręcznie),
    bo użytkownik i okno dostają to zdanie z wyniku, nie z opisu w KPiR."""
    oznacz_profil_vat(conn, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    faktura = _dodaj(cfg, conn, ("2026-08-08", "PL-IMP-09", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    wynik = _korekta_importu(
        cfg, conn, faktura.faktura_zakupu_id,
        data_przyczyny=date(2026, 8, 8), data_otrzymania=date(2026, 9, 20), data_wystawienia=date(2026, 9, 20),
        kwota_netto_roznicy="-200.00",
    )

    assert "Popraw koszt za 2026-08 w rozliczeniu PIT" in wynik.koszt_opis
    assert "200,00 zł" in wynik.koszt_opis


def test_nota_z_data_przyczyny_przed_importem_to_odmowa_bez_zapisu(cfg, conn):
    """Import UE 1000,00 zł netto z 8.09.2026. Nota −200,00 zł z literówką w roku: data przyczyny 8.09.2025. K_29 −200,00
    i K_30 −46,00 (ręcznie: 23 % z 200,00) trafiłyby do rejestru za wrzesień 2025, przed powstaniem importu. Program
    odmawia przed zapisem i nie zmienia bazy."""
    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _dodaj(cfg, conn, ("2026-09-08", "DA-1000-D", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    faktur_przed = conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        _korekta_importu(cfg, conn, faktura.faktura_zakupu_id, data_przyczyny=date(2025, 9, 8))

    assert blad.value.kod == "rejestr_vat.korekta_importu_data"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == faktur_przed


def test_nota_odswieza_eksport_sprzedazy_i_zakupu(cfg, conn):
    """Import UE 1000,00 zł netto, VAT 230,00 zł. Nota −200,00 zł. Ręcznie: 1000 − 200 = 800,00 w K_29 i K_42,
    230 − 46 = 184,00 w K_30 i K_43. Po zapisie noty pliki CSV rejestru za 2026 muszą pokazywać te kwoty, a nie
    stare 1000,00 i 230,00: eksport jest nieodświeżony bez `eksportuj_po_zmianie`, tak jak po zakupie."""
    import csv

    oznacz_profil_vat(conn, status_vat="czynny")
    faktura = _dodaj(cfg, conn, ("2026-09-08", "DA-1000-E", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"))
    _korekta_importu(cfg, conn, faktura.faktura_zakupu_id, data_przyczyny=date(2026, 9, 8))

    sprzedaz = cfg.sciezka("eksport") / "rejestr-vat-sprzedaz-2026.csv"
    zakup = cfg.sciezka("eksport") / "rejestr-vat-zakup-2026.csv"
    with sprzedaz.open(encoding="utf-8", newline="") as f:
        k29 = [w["k_29"] for w in csv.DictReader(f) if w["k_29"]]
    with zakup.open(encoding="utf-8", newline="") as f:
        k42 = [w["k_42"] for w in csv.DictReader(f) if w["k_42"]]
    assert k29 == ["800.00"]
    assert k42 == ["800.00"]


def test_zakup_z_obowiazkiem_w_zamknietym_miesiacu_mowi_ze_wpisu_nie_da_sie_wycofac(cfg, conn):
    """Usługa wykonana 28.04.2026 (obowiązek VAT w kwietniu), faktura z 5.05.2026, kwiecień zamknięty, maj otwarty.
    Ręcznie: 1000,00 zł netto, VAT 230,00 zł (23 %). Zakup się zapisuje (VAT za kwiecień, KPiR za maj), ale wynik
    musi mówić, że wpisu nie da się wycofać w zamkniętym miesiącu obowiązku, a plik JPK trzeba sprawdzić albo skorygować.
    Bez tego zdania program zapisuje po cichu, a wycofanie potem odmawia bez wyjaśnienia."""
    oznacz_profil_vat(conn, status_vat="czynny")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-04")

    wynik = _dodaj(
        cfg, conn,
        ("2026-05-05", "DA-KWIECIEN-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1000.00", "230.00"),
        data_wykonania="2026-04-28",
    )

    assert wynik.faktura_zakupu_id is not None
    assert "nie da się wycofać" in wynik.opis_vat or "nie da sie wycofac" in wynik.opis_vat.lower()
