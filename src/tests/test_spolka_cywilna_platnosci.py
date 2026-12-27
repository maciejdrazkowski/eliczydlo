"""Płatności miesiąca spółki cywilnej: w krok 6 i w `uslugi.podatki.dane_platnosci` zostaje VAT
spółki (jej NIP, jej mikrorachunek), bez PIT-36L i składki zdrowotnej, które płacą wspólnicy
(art. 8 ust. 1 ustawy o PIT). Zaliczki wspólników są informacją, nie zobowiązaniem spółki: nie
wchodzą do sumy i nie mają kodu QR.

Kwoty liczone ręcznie:
- wrzesień 2026: faktura 1000,00 netto i 230,00 VAT na sprzedaży, bez zakupów. P_51 = 230,00 zł.
- przychód 20 000,00 zł netto w KPiR za wrzesień 2026, dwóch wspólników po 1/2: dochód udziału
  10 000,00 zł, zaliczka liniowa 19 % = 1 900,00 zł każdemu (art. 30c ust. 1 ustawy o PIT).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rejestr_vat_model
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, zasiej_zbieg_tytulow
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy
from tests.test_uslugi_rozliczenie_procesy import _zasiej_podmiot

OKRES = "2026-09"
DZISIAJ = date(2026, 10, 1)


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Spółka Testowa", "forma_prawna": "sp_cywilna"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "jpk": {"kod_urzedu_skarbowego": "0202", "srodowisko_domyslne": "test"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "spolka.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nazwa="Spółka Testowa")
    zasiej_zbieg_tytulow(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    # Profil czynny miesięcznik od początku działalności: krok 6 pyta o metodę VAT i bez profilu
    # odmawia (tri-stan), więc test sieje jawną częstotliwość.
    podatki_profil.zapisz(
        polaczenie,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    faktura_id = _dodaj_fakture_sprzedazy(polaczenie, numer="FV/2026/9", data="2026-09-05")
    rejestr_vat_model.zasilanie_sprzedaz(polaczenie, faktura_id)
    yield polaczenie
    polaczenie.close()


def _przychod_wrzesien(conn) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("20000.00"),
        nip_pracodawcow=[],
    )


def _dwoch_wspolnikow_i_zaliczki(cfg, conn) -> None:
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        uslugi_spolka.dodaj_wspolnika(
            cfg,
            conn,
            kontekst=kontekst_testowy("test płatności spółki"),
            nazwa=nazwa,
            udzial=Fraction(1, 2),
            forma_opodatkowania="liniowy",
            obowiazuje_od=date(2026, 1, 1),
        )
    for wspolnik in uslugi_spolka.wspolnicy(cfg, conn):
        for miesiac in (f"2026-{m:02d}" for m in range(1, 10)):
            uslugi_spolka.zapisz_skladki_z_napisu(
                cfg,
                conn,
                kontekst=kontekst_testowy("test płatności spółki"),
                wspolnik_id=wspolnik.id,
                miesiac=miesiac,
                spoleczne="0",
                zdrowotna="0",
            )
    uslugi_spolka.policz_zaliczki(
        cfg, conn, kontekst=kontekst_testowy("test płatności spółki"), miesiac=OKRES
    )


def test_krok_6_spolki_cywilnej_to_tylko_vat_bez_odmowy_i_bez_pit(cfg, conn):
    # Brak deklaracji za sierpień w programie: P_39 września wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy("nadwyżka P_39 września"))
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ)

    assert [p.rodzaj for p in wynik.pozycje] == [wplaty.RODZAJ_VAT]
    vat = wynik.pozycje[0]
    assert vat.kwota == Decimal("230.00")
    assert vat.odbiorca == "Urząd Skarbowy w Bolesławcu, ul. Testowa 1, 00-001 Warszawa"
    # Mikrorachunek liczony z NIP-u spółki, a nie z wspólnika.
    assert vat.rachunek == podatki_mikrorachunek.numer_z_odstepami(NIP_TESTOWY)
    assert NIP_TESTOWY in vat.tytul_przelewu
    assert wynik.razem == Decimal("230.00")
    assert wynik.pozostalo == Decimal("230.00")


def test_krok_6_zaliczki_wspolnikow_sa_informacja_bez_sumy_i_bez_qr(cfg, conn):
    # Brak deklaracji za sierpień w programie: P_39 września wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy("nadwyżka P_39 września"))
    _przychod_wrzesien(conn)
    _dwoch_wspolnikow_i_zaliczki(cfg, conn)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ)

    # Zaliczka wspólnika nie jest pozycją: nie ma dla niej wiersza ani kodu QR.
    assert [p.rodzaj for p in wynik.pozycje] == [wplaty.RODZAJ_VAT]
    assert wynik.razem == Decimal("230.00")
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        zdanie = next(z for z in wynik.informacje if nazwa in z)
        assert "(1/2)" in zdanie
        assert formatuj_kwote(Decimal("1900.00")) in zdanie
        assert "mikrorachunek" in zdanie


def test_krok_6_bez_policzonych_zaliczek_mowi_co_zrobic_a_nie_podaje_zera(cfg, conn):
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, OKRES, dzisiaj=DZISIAJ)

    assert any(
        "nie są policzone" in zdanie and "spolka zaliczki policz" in zdanie
        for zdanie in wynik.informacje
    )


def test_dane_platnosci_spolki_cywilnej_vat_i_informacja_o_zaliczkach(cfg, conn):
    # Brak deklaracji za sierpień w programie: P_39 września wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy("nadwyżka P_39 września"))
    _przychod_wrzesien(conn)
    _dwoch_wspolnikow_i_zaliczki(cfg, conn)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, OKRES, dzisiaj=DZISIAJ)

    assert [z.rodzaj for z in dane.zobowiazania] == [wplaty.RODZAJ_VAT]
    assert dane.do_zaplaty_razem_dec == Decimal("230.00")
    assert len(dane.informacje) == 2
    assert all("mikrorachunek" in zdanie for zdanie in dane.informacje)


def test_dane_platnosci_jdg_nie_dostaje_informacji_o_wspolnikach(tmp_path):
    """Podmiot JDG nie ma wspólników: `informacje` zostaje puste, a PIT-36L i składka zostają."""
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    try:
        dane = uslugi_podatki.dane_platnosci(cfg, conn, OKRES, dzisiaj=DZISIAJ)
    finally:
        conn.close()

    assert dane.informacje == ()
    assert {z.rodzaj for z in dane.zobowiazania} == {
        wplaty.RODZAJ_ZALICZKA_PIT,
        wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        wplaty.RODZAJ_VAT,
    }


