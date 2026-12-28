"""Korekta i zaliczka zakupu z KSeF w KPiR (JDG): rodzaj w pisowni programu, przyczyna korekty i miesiąc kosztu.

Faktury wchodzą przez `ksef pull` na atrapie KSeF (XML FA(3) z `buduj_fa3`), potem księguje je `uslugi.kpir`.

Liczby policzone ręcznie, nie funkcjami testowanymi:
- faktura zakupu z 12.10.2026: netto 10 000,00 zł, VAT 2 300,00 zł (koszt 10 000,00 w 2026-10, VAT 2 300,00 w K_43),
- korekta z 30.11.2026, otrzymana 1.12.2026: netto -1 000,00 zł, VAT -230,00 zł.
  Przyczyna `pozostale` (koszt w miesiącu otrzymania 2026-12): kol. 15 korekty 0,00, kol. 11 (przychód) 1 000,00,
  K_43 = -230,00. Przyczyna `blad_rachunkowy` (koszt w miesiącu pierwotnym 2026-10): kol. 15 korekty -1 000,00 w 2026-10,
  kol. 11 0,00, K_43 = -230,00.
- zaliczka z 12.10.2026: 1230,00 zł brutto = 1000,00 netto + 230,00 VAT. KPiR bierze ją jak zwykły zakup w 2026-10:
  kol. 15 1000,00, K_43 = 230,00.
- korekta zaliczki z 30.11.2026, otrzymana 1.12.2026: zaliczka 1230,00 -> 615,00 zł brutto, czyli różnica -500,00 zł
  netto i -115,00 zł VAT. Przyczyna `pozostale` w 2026-12, bez innych kosztów tego miesiąca: kol. 15 0,00, kol. 11 500,00
  (nadwyżka ponad koszty miesiąca to przychód, art. 22 ust. 7d PIT), K_43 = -115,00.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, DaneKorekty, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_ksef_pull import CONFIG_TOML, _klient_faktur, _meta, _pull, _skrot_naglowka

_HWM = "2026-12-02T00:00:00+00:00"
_NIP_FIRMY = "1122003017"
_NIP_DOSTAWCY = "1112223344"
_KSEF_FV = "1112223344-20261012-AAAAAAAAAAAA-01"
_KSEF_KOR = "1112223344-20261130-BBBBBBBBBBBB-02"
_KSEF_ZAL = "1112223344-20261012-CCCCCCCCCCCC-03"
_KSEF_KOR_ZAL = "1112223344-20261130-DDDDDDDDDDDD-04"


@pytest.fixture
def cfg(tmp_path):
    """JDG (KPiR) na konfiguracji pobierania z `test_ksef_pull`, z jawną formą prawną."""
    toml = CONFIG_TOML.replace(f'nip = "{_NIP_FIRMY}"', f'nip = "{_NIP_FIRMY}"\nforma_prawna = "jdg"', 1)
    (tmp_path / "config.toml").write_text(toml, encoding="utf-8")
    return core_config.wczytaj(tmp_path)


def _podmiot(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _pozycja(cena: str) -> PozycjaFaktury:
    return PozycjaFaktury(nazwa="Usługa doradcza", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal(cena), stawka_vat="23")


def _dane(numer: str, data: date, **zmiany) -> DaneFaktury:
    """Wspólna część faktur zakupu z atrapy KSeF: dostawca wystawia, JDG jest nabywcą."""
    baza = dict(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=data,
        data_sprzedazy=data,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot(_NIP_DOSTAWCY, "Dostawca Testowy"),
        nabywca=_podmiot(_NIP_FIRMY, "kowalski.example"),
        tryb_vat="vat",
        pozycje=(_pozycja("10000.00"),),
    )
    baza.update(zmiany)
    return DaneFaktury(**baza)


def _xml_faktury_zakupu(numer: str, data: date) -> bytes:
    return buduj_fa3(_dane(numer, data))


def _xml_korekty_zakupu(numer: str, data: date) -> bytes:
    """Korekta FV: stan przed (10 000,00) i po (9 000,00) netto, różnica -1 000,00 zł netto. Brutto korygowanej 12 300,00 zł."""
    przed = _pozycja("10000.00")
    return buduj_fa3(
        _dane(
            numer, data,
            pozycje=(replace(przed, stan_przed=True), replace(przed, cena_netto=Decimal("9000.00"))),
            korekta=DaneKorekty(
                przyczyna="Błąd w cenie usługi",
                typ=2,
                data_wystawienia_korygowanej=date(2026, 10, 12),
                numer_korygowanej="FV/2026/10",
                nr_ksef_korygowanej=_KSEF_FV,
                kwota_przed=Decimal("12300.00"),
            ),
        )
    )


def _xml_zaliczki_zakupu(numer: str) -> bytes:
    """Zaliczka 1230,00 zł brutto (1000,00 netto, 23 %) z 12.10.2026, FA(3) rodzaju ZAL."""
    return buduj_fa3(
        _dane(
            numer, date(2026, 10, 12),
            pozycje=(_pozycja("1000.00"),),
            zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 10, 12)),
        )
    )


def _xml_korekty_zaliczki_zakupu(numer: str) -> bytes:
    """Korekta zaliczki 1230,00 -> 615,00 zł brutto z 30.11.2026: różnica -500,00 netto i -115,00 VAT."""
    zamowienie = _pozycja("1000.00")
    przed = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 10, 12))
    po = DaneZaliczki(kwota_zaplaty=Decimal("615.00"), stawka="23", data_otrzymania=date(2026, 10, 12))
    return buduj_fa3(
        _dane(
            numer, date(2026, 11, 30),
            data_sprzedazy=date(2026, 10, 12),
            pozycje=(replace(zamowienie, stan_przed=True), zamowienie),
            zaliczka=po,
            korekta=DaneKorekty(
                przyczyna="Zmiana wysokosci zaliczki",
                typ=2,
                data_wystawienia_korygowanej=date(2026, 10, 12),
                numer_korygowanej="ZAL/2026/10",
                nr_ksef_korygowanej=_KSEF_ZAL,
                rodzaj_korygowanej="ZAL",
                zaliczka_przed=przed,
            ),
        )
    )


def _meta_faktury(nr_ksef: str, numer: str, data: str, typ: str, netto: float, vat: float, brutto: float) -> dict:
    meta = _meta(nr_ksef, numer, _NIP_DOSTAWCY, f"{data}T10:00:00+00:00")
    meta.update(
        issueDate=data,
        invoicingDate=f"{data}T10:00:00+00:00",
        acquisitionDate=f"{data}T10:00:05+00:00",
        netAmount=netto,
        vatAmount=vat,
        grossAmount=brutto,
        invoiceType=typ,
    )
    return meta


def _pobierz(cfg, pary: list[tuple[dict, bytes]]) -> list[str]:
    """Pobranie faktur z KSeF na atrapie. Zwraca numery KSeF wstawione do bazy."""
    client = _klient_faktur(
        [meta for meta, _ in pary],
        _HWM,
        {meta["ksefNumber"]: (xml, _skrot_naglowka(xml)) for meta, xml in pary},
        [],
    )
    wynik = _pull(cfg, srodowisko="test", client=client)
    assert wynik.kwarantanna == []
    return wynik.nowe


def _pobierz_faktury(cfg) -> None:
    xml_fv = _xml_faktury_zakupu("FV/2026/10", date(2026, 10, 12))
    xml_kor = _xml_korekty_zakupu("FK/2026/11", date(2026, 11, 30))
    meta_fv = _meta_faktury(_KSEF_FV, "FV/2026/10", "2026-10-12", "Vat", 10000.0, 2300.0, 12300.0)
    meta_kor = _meta_faktury(_KSEF_KOR, "FK/2026/11", "2026-11-30", "Kor", -1000.0, -230.0, -1230.0)
    meta_kor["acquisitionDate"] = "2026-12-01T10:00:05+00:00"
    meta_kor["invoicingDate"] = "2026-12-01T10:00:00+00:00"
    assert sorted(_pobierz(cfg, [(meta_fv, xml_fv), (meta_kor, xml_kor)])) == sorted([_KSEF_FV, _KSEF_KOR])


def _pobierz_zaliczke_i_korekte(cfg) -> None:
    xml_zal = _xml_zaliczki_zakupu("ZAL/2026/10")
    xml_kor = _xml_korekty_zaliczki_zakupu("FK/2026/11")
    meta_zal = _meta_faktury(_KSEF_ZAL, "ZAL/2026/10", "2026-10-12", "Zal", 1000.0, 230.0, 1230.0)
    meta_kor = _meta_faktury(_KSEF_KOR_ZAL, "FK/2026/11", "2026-11-30", "KorZal", -500.0, -115.0, -615.0)
    meta_kor["acquisitionDate"] = "2026-12-01T10:00:05+00:00"
    meta_kor["invoicingDate"] = "2026-12-01T10:00:00+00:00"
    assert sorted(_pobierz(cfg, [(meta_zal, xml_zal), (meta_kor, xml_kor)])) == sorted([_KSEF_ZAL, _KSEF_KOR_ZAL])


def _przygotuj_ksiegi(cfg):
    conn = db.polacz(cfg.sciezka("baza_danych"))
    oznacz_podmiot(conn)
    wstaw_rachunek_wlasny_domyslny(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    return conn


def _id_faktury(conn, nr_ksef: str) -> int:
    return conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)).fetchone()[0]


def _rodzaj(conn, faktura_id: int) -> str:
    return conn.execute("SELECT rodzaj_faktury FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0]


def _kpir(conn, wpis_id: int) -> tuple[Decimal, Decimal]:
    """(kol. 15 pozostałe wydatki, kol. 11 razem przychód). Zero bez znaku zapisuje się jako "0"."""
    kol15, kol11 = conn.execute(
        "SELECT kol15_pozostale_wydatki, kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()
    return Decimal(kol15), Decimal(kol11)


def _k_43(conn, faktura_id: int) -> Decimal:
    return Decimal(
        conn.execute("SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)).fetchone()[0]
    )


@pytest.mark.parametrize(
    "przyczyna, miesiac, kol15_korekty, kol11_korekty",
    [
        ("pozostale", "2026-12", "0.00", "1000.00"),
        ("blad_rachunkowy", "2026-10", "-1000.00", "0.00"),
    ],
)
def test_korekta_jdg_z_ksef_ksieguje_koszt_wedlug_przyczyny(cfg, przyczyna, miesiac, kol15_korekty, kol11_korekty):
    """Rodzaj `Kor` z KSeF trafia do KPiR jako korekta, bo program zna pisownię KOR. Przyczyna decyduje o miesiącu:
    `pozostale` to koszt w miesiącu otrzymania, a `blad_rachunkowy` wraca do miesiąca pierwotnego."""
    _pobierz_faktury(cfg)
    conn = _przygotuj_ksiegi(cfg)
    try:
        fv_id = _id_faktury(conn, _KSEF_FV)
        kor_id = _id_faktury(conn, _KSEF_KOR)
        assert _rodzaj(conn, kor_id) == "KOR"
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup FV"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )

        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta"), miesiac=miesiac,
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty=przyczyna,
        )

        assert _kpir(conn, wynik.wpis_id) == (Decimal(kol15_korekty), Decimal(kol11_korekty))
        assert _k_43(conn, kor_id) == Decimal("-230.00")
        assert _k_43(conn, fv_id) == Decimal("2300.00")
    finally:
        conn.close()


def test_zaliczka_i_korekta_zaliczki_jdg_ida_w_koszt_i_przychod_wedlug_miesiaca(cfg):
    """Zaliczka `Zal` z KSeF wchodzi w KPiR jak zwykły zakup w miesiącu wystawienia (2026-10): kol. 15 = 1000,00,
    K_43 = 230,00. Korekta zaliczki `KorZal` -500,00 netto z przyczyną `pozostale` wchodzi w grudzień bez innych kosztów
    tego miesiąca: kol. 15 = 0,00, nadwyżka 500,00 to kol. 11, a K_43 = -115,00."""
    _pobierz_zaliczke_i_korekte(cfg)
    conn = _przygotuj_ksiegi(cfg)
    try:
        zal_id = _id_faktury(conn, _KSEF_ZAL)
        kor_id = _id_faktury(conn, _KSEF_KOR_ZAL)
        assert _rodzaj(conn, zal_id) == "ZAL"
        assert _rodzaj(conn, kor_id) == "KOR_ZAL"

        wynik_zal = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, zal_id, kontekst=kontekst_testowy("zaliczka"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )
        assert _kpir(conn, wynik_zal.wpis_id) == (Decimal("1000.00"), Decimal("0"))
        assert _k_43(conn, zal_id) == Decimal("230.00")

        wynik_kor = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta zaliczki"), miesiac="2026-12",
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty="pozostale",
        )
        assert _kpir(conn, wynik_kor.wpis_id) == (Decimal("0"), Decimal("500.00"))
        assert _k_43(conn, kor_id) == Decimal("-115.00")
    finally:
        conn.close()
