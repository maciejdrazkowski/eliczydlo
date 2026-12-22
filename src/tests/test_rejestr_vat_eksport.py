"""Testy `rejestr_vat.eksport` — determinizm i format CSV (ten sam
wzorzec co `test_eksport.py` dla `kpir.eksport`)."""

from __future__ import annotations

import csv
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.rejestr_vat import eksport as rv_eksport
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import przemieszczenia, raport_kasy, wewnetrzny
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_eksport_sprzedaz_naglowek_i_wiersz(conn, tmp_path):
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    rv.zasilanie_sprzedaz(conn, faktura_id)

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz.csv")
    tresc = sciezka.read_text(encoding="utf-8")
    linie = tresc.splitlines()
    assert linie[0].split(",")[:3] == ["okres", "faktura_sprzedazy_id", "nr_kontrahenta"]
    assert len(linie) == 2  # nagłówek + 1 wiersz
    assert "\r" not in tresc  # lineterminator="\n" wymuszony jawnie


def test_eksport_sprzedaz_filtruje_po_roku(conn, tmp_path):
    id_2025 = _dodaj_fakture_sprzedazy(conn, numer="FV/2025/1", data="2025-12-20")
    id_2026 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-01-05")
    rv.zasilanie_sprzedaz(conn, id_2025)
    rv.zasilanie_sprzedaz(conn, id_2026)

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz-2026.csv")
    linie = sciezka.read_text(encoding="utf-8").splitlines()
    assert len(linie) == 2  # nagłówek + tylko faktura 2026


def test_eksport_deterministyczny_bajt_w_bajt(conn, tmp_path):
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    rv.zasilanie_sprzedaz(conn, faktura_id)

    p1 = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "a.csv")
    p2 = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "b.csv")
    assert p1.read_bytes() == p2.read_bytes()


def test_eksport_sprzedazy_wlicza_raport_kasy_i_wew_jak_jpk(conn, tmp_path):
    """Sprzedaż bez faktury wchodzi do eksportu tak jak do JPK_V7 (`jpk.dane`): RO i WEW z tym samym
    rokiem i kwotami K_19/K_20. Ręcznie: RO 1230,00 zł brutto na 23 % to 1000,00 + 230,00 zł; WEW przekazanie
    500,00 zł na 23 % z prawem do odliczenia to 500,00 + 115,00 zł. Razem K_19 1500,00 zł, K_20 345,00 zł."""
    raport = raport_kasy.przygotuj(data_raportu=date(2026, 3, 10), stawka="23", brutto=Decimal("1230.00"))
    raport_kasy.zapisz(conn, raport)
    dokument = wewnetrzny.przygotuj(
        conn,
        rodzaj="przekazanie",
        data_zdarzenia=date(2026, 3, 12),
        nazwa_odbiorcy="Jan Testowy",
        wartosc=Decimal("500.00"),
        stawka="23",
        prawo_do_odliczenia="pelne",
    )
    wewnetrzny.zapisz(conn, dokument)

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz-2026.csv")

    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))
    assert [w["typ_dokumentu"] for w in wiersze] == ["RO", "WEW"]
    assert [w["dowod_sprzedazy"] for w in wiersze] == ["RO/2026/0001", "WEW/2026/0001"]
    assert sum(Decimal(w["k_19"]) for w in wiersze) == Decimal("1500.00")
    assert sum(Decimal(w["k_20"]) for w in wiersze) == Decimal("345.00")


def test_eksport_niesie_wdt_i_wnt_z_przemieszczenia_jak_jpk(conn, tmp_path):
    """Przemieszczenie WDT idzie do eksportu sprzedaży jako K_21, a WNT z prawem do odliczenia do zakupu jako
    K_42/K_43, tak jak w JPK (`jpk.dane`). Rok z samymi przemieszczeniami ma plik sprzedaży.
    Ręcznie: WDT 10 000,00 zł (K_21 10 000,00); WNT 2 000,00 zł, VAT 23 % = 460,00 zł (K_42 2 000,00, K_43 460,00)."""
    wdt = przemieszczenia.przygotuj(
        rodzaj="wdt", data=date(2026, 3, 10), kraj="DE", wartosc=Decimal("10000.00"), nr_vat_ue="DE123456789"
    )
    wnt = przemieszczenia.przygotuj(
        rodzaj="wnt",
        data=date(2026, 3, 12),
        kraj="DE",
        wartosc=Decimal("2000.00"),
        nr_vat_ue="DE123456789",
        stawka="23",
        prawo_do_odliczenia="pelne",
    )
    with transakcja(conn):
        przemieszczenia.zapisz(conn, wdt)
        przemieszczenia.zapisz(conn, wnt)

    sprzedaz = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz-2026.csv")
    with sprzedaz.open(encoding="utf-8", newline="") as f:
        wiersze_sprzedazy = list(csv.DictReader(f))
    assert [Decimal(w["k_21"]) for w in wiersze_sprzedazy if w["k_21"]] == [Decimal("10000.00")]

    zakup = rv_eksport.eksportuj_zakup(conn, 2026, tmp_path / "zakup-2026.csv")
    with zakup.open(encoding="utf-8", newline="") as f:
        wiersze_zakupu = list(csv.DictReader(f))
    assert len(wiersze_zakupu) == 1
    assert (Decimal(wiersze_zakupu[0]["k_42"]), Decimal(wiersze_zakupu[0]["k_43"])) == (
        Decimal("2000.00"),
        Decimal("460.00"),
    )


def test_lata_sprzedazy_widza_rok_z_samymi_przemieszczeniami(conn):
    """Rok bez faktur, raportu kasy i WEW, z samym WDT z przemieszczenia, też dostaje plik sprzedaży."""
    wdt = przemieszczenia.przygotuj(
        rodzaj="wdt", data=date(2026, 3, 10), kraj="DE", wartosc=Decimal("10000.00"), nr_vat_ue="DE123456789"
    )
    with transakcja(conn):
        przemieszczenia.zapisz(conn, wdt)

    assert uslugi_rejestr_vat._lata_sprzedazy(conn) == [2026]


def test_eksport_zakup_wiersz(conn, tmp_path):
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    sciezka = rv_eksport.eksportuj_zakup(conn, 2026, tmp_path / "zakup.csv")
    linie = sciezka.read_text(encoding="utf-8").splitlines()
    assert len(linie) == 2
    assert "1000.00" in linie[1]
    assert "230.00" in linie[1]


def test_eksportuj_wszystko_zwraca_obie_sciezki(conn, tmp_path):
    faktura_sprzedaz_id = _dodaj_fakture_sprzedazy(conn)
    faktura_zakup_id = _dodaj_fakture_zakupu(conn)
    rv.zasilanie_sprzedaz(conn, faktura_sprzedaz_id)
    rv.zasilanie_zakup(conn, faktura_zakup_id)

    pliki = rv_eksport.eksportuj_wszystko(conn, tmp_path, 2026)
    nazwy = {p.name for p in pliki}
    assert nazwy == {"rejestr-vat-sprzedaz-2026.csv", "rejestr-vat-zakup-2026.csv"}
    for p in pliki:
        assert p.is_file()
