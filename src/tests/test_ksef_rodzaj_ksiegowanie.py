"""Korekta zakupu z KSeF w KPiR (JDG): rodzaj z KSeF w pisowni programu, przyczyna korekty i miesiąc kosztu.

Faktury wchodzą przez `ksef pull` na atrapie KSeF (XML FA(3) z `buduj_fa3`), potem księguje je `uslugi.kpir`.

Liczby policzone ręcznie, nie funkcjami testowanymi:
- faktura zakupu z 12.10.2026: netto 10 000,00 zł, VAT 2 300,00 zł (koszt 10 000,00 w 2026-10, VAT 2 300,00 w K_43),
- korekta z 30.11.2026, otrzymana 1.12.2026: netto -1 000,00 zł, VAT -230,00 zł.
Przyczyna `pozostale` (koszt w miesiącu otrzymania 2026-12): kol. 15 korekty 0,00, kol. 11 (przychód) 1 000,00,
K_43 = -230,00. Przyczyna `blad_rachunkowy` (koszt w miesiącu pierwotnym 2026-10): kol. 15 korekty -1 000,00 w 2026-10,
kol. 11 0,00, K_43 = -230,00.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, DaneKorekty, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_ksef_pull import CONFIG_TOML, _klient_faktur, _meta, _pull, _skrot_naglowka

_HWM = "2026-12-02T00:00:00+00:00"
_NIP_FIRMY = "1122003017"
_NIP_DOSTAWCY = "1112223344"
_KSEF_FV = "1112223344-20261012-AAAAAAAAAAAA-01"
_KSEF_KOR = "1112223344-20261130-BBBBBBBBBBBB-02"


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


def _xml_faktury_zakupu(numer: str, data: date) -> bytes:
    return buduj_fa3(
        DaneFaktury(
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
    )


def _xml_korekty_zakupu(numer: str, data: date) -> bytes:
    """Korekta FV: stan przed (10 000,00) i po (9 000,00) netto, różnica -1 000,00 zł netto. Brutto korygowanej 12 300,00 zł."""
    przed = _pozycja("10000.00")
    return buduj_fa3(
        DaneFaktury(
            jst=False, gv=False,
            numer=numer,
            data_wystawienia=data,
            data_sprzedazy=data,
            miejsce_wystawienia="Testowo",
            sprzedawca=_podmiot(_NIP_DOSTAWCY, "Dostawca Testowy"),
            nabywca=_podmiot(_NIP_FIRMY, "kowalski.example"),
            tryb_vat="vat",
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


def _pobierz_faktury(cfg) -> None:
    """Pobranie obu faktur z KSeF na atrapie. Zakup wchodzi do bazy z rodzajem w pisowni programu."""
    xml_fv = _xml_faktury_zakupu("FV/2026/10", date(2026, 10, 12))
    xml_kor = _xml_korekty_zakupu("FK/2026/11", date(2026, 11, 30))
    meta_fv = _meta(_KSEF_FV, "FV/2026/10", _NIP_DOSTAWCY, "2026-10-12T10:00:00+00:00")
    meta_fv.update(
        issueDate="2026-10-12",
        invoicingDate="2026-10-12T10:00:00+00:00",
        acquisitionDate="2026-10-12T10:00:05+00:00",
        netAmount=10000.0,
        vatAmount=2300.0,
        grossAmount=12300.0,
        invoiceType="Vat",
    )
    meta_kor = _meta(_KSEF_KOR, "FK/2026/11", _NIP_DOSTAWCY, "2026-12-01T10:00:00+00:00")
    meta_kor.update(
        issueDate="2026-11-30",
        invoicingDate="2026-12-01T10:00:00+00:00",
        acquisitionDate="2026-12-01T10:00:05+00:00",
        netAmount=-1000.0,
        vatAmount=-230.0,
        grossAmount=-1230.0,
        invoiceType="Kor",
    )
    client = _klient_faktur(
        [meta_fv, meta_kor],
        _HWM,
        {_KSEF_FV: (xml_fv, _skrot_naglowka(xml_fv)), _KSEF_KOR: (xml_kor, _skrot_naglowka(xml_kor))},
        [],
    )
    wynik = _pull(cfg, srodowisko="test", client=client)
    assert sorted(wynik.nowe) == sorted([_KSEF_FV, _KSEF_KOR])
    assert wynik.kwarantanna == []


def _przygotuj_ksiegi(cfg):
    conn = db.polacz(cfg.sciezka("baza_danych"))
    oznacz_podmiot(conn)
    wstaw_rachunek_wlasny_domyslny(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    return conn


def _id_faktury(conn, nr_ksef: str) -> int:
    return conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)).fetchone()[0]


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
        assert conn.execute("SELECT rodzaj_faktury FROM faktura_zakupu WHERE id = ?", (kor_id,)).fetchone()[0] == "KOR"
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup FV"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )

        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta"), miesiac=miesiac,
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty=przyczyna,
        )

        kpir = conn.execute(
            "SELECT kol15_pozostale_wydatki, kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
        ).fetchone()
        # Zero bez znaku zapisuje się w bazie jako "0", więc liczby porównujemy jako `Decimal`.
        assert (Decimal(kpir[0]), Decimal(kpir[1])) == (Decimal(kol15_korekty), Decimal(kol11_korekty))
        k_43 = conn.execute(
            "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (kor_id,)
        ).fetchone()[0]
        assert Decimal(k_43) == Decimal("-230.00")
        k_43_fv = conn.execute(
            "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (fv_id,)
        ).fetchone()[0]
        assert Decimal(k_43_fv) == Decimal("2300.00")
    finally:
        conn.close()
