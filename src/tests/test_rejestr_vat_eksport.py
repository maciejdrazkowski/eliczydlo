"""Testy `rejestr_vat.eksport` — determinizm i format CSV (ten sam
wzorzec co `test_eksport.py` dla `kpir.eksport`)."""

from __future__ import annotations

import csv
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import eksport as rv_eksport
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import raport_kasy, wewnetrzny
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.conftest import kontekst_testowy
from tests.test_raport_kasy_usuwanie import spolka  # noqa: F401 — fikstura spółki z okresem 2026 i planem kont
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_eksport_sprzedaz_naglowek_i_wiersz(conn, tmp_path):
    """Faktura 1000,00 zł netto na 23 %, VAT 230,00 zł (ręcznie): K_19 = 1000.00, K_20 = 230.00, pozostałe K puste."""
    faktura_id = _dodaj_fakture_sprzedazy(conn)
    rv.zasilanie_sprzedaz(conn, faktura_id)

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz.csv")
    assert b"\r" not in sciezka.read_bytes()  # lineterminator="\n" wymuszony jawnie
    with sciezka.open(encoding="utf-8", newline="") as f:
        czytnik = csv.DictReader(f)
        wiersze = list(czytnik)
    assert czytnik.fieldnames[:3] == ["okres", "faktura_sprzedazy_id", "nr_kontrahenta"]
    assert len(wiersze) == 1  # nagłówek i 1 wiersz
    wiersz = wiersze[0]
    assert (wiersz["k_19"], wiersz["k_20"]) == ("1000.00", "230.00")
    pozostale_k = ("k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_21", "k_22")
    assert [wiersz[k] for k in pozostale_k] == [""] * len(pozostale_k)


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
        zamkniete_okresy=frozenset(),
    )
    wewnetrzny.zapisz(conn, dokument)

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz-2026.csv")

    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))
    assert [w["typ_dokumentu"] for w in wiersze] == ["RO", "WEW"]
    assert [w["dowod_sprzedazy"] for w in wiersze] == ["RO/2026/0001", "WEW/2026/0001"]
    assert sum(Decimal(w["k_19"]) for w in wiersze) == Decimal("1500.00")
    assert sum(Decimal(w["k_20"]) for w in wiersze) == Decimal("345.00")


def test_eksport_raportu_kasy_zw_i_0_procent_w_k10_i_k13(conn, tmp_path):
    """RO zw 1000,00 zł w K_10, RO 0 % 500,00 zł w K_13; pozostałe kolumny kwot puste (uwaga recenzji C231)."""
    raport_kasy.zapisz(conn, raport_kasy.przygotuj(data_raportu=date(2026, 3, 10), stawka="zw", brutto=Decimal("1000.00")))
    raport_kasy.zapisz(conn, raport_kasy.przygotuj(data_raportu=date(2026, 3, 11), stawka="0", brutto=Decimal("500.00")))

    sciezka = rv_eksport.eksportuj_sprzedaz(conn, 2026, tmp_path / "sprzedaz.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))

    assert [(w["typ_dokumentu"], w["k_10"], w["k_13"], w["k_19"]) for w in wiersze] == [
        ("RO", "1000.00", "", ""),
        ("RO", "", "500.00", ""),
    ]


def test_eksport_zakup_wiersz(conn, tmp_path):
    """Zakup 1000,00 zł netto, VAT 230,00 zł, nie środek trwały (ręcznie): netto do K_42, VAT do K_43,
    K_40 i K_41 puste."""
    faktura_id = _dodaj_fakture_zakupu(conn)
    rv.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")

    sciezka = rv_eksport.eksportuj_zakup(conn, 2026, tmp_path / "zakup.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))
    assert len(wiersze) == 1
    wiersz = wiersze[0]
    assert (wiersz["k_42"], wiersz["k_43"]) == ("1000.00", "230.00")
    assert (wiersz["k_40"], wiersz["k_41"]) == ("", "")


def test_zapis_i_usuniecie_raportu_kasy_odswiezaja_csv_sprzedazy(spolka):
    """Raport RO na 1230,00 zł brutto (23 %) zapisany w 2026 trafia do `rejestr-vat-sprzedaz-2026.csv` od razu, a jego
    usunięcie zdejmuje numer z pliku. Eksport idzie po zatwierdzeniu zapisu, więc plik pokazuje stan bazy po każdej z tych
    operacji, bez ręcznego eksportu."""
    cfg, conn = spolka
    wynik = uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg,
        conn,
        kontekst=kontekst_testowy("raport kasy"),
        data_raportu="2026-12-10",
        brutto="1230,00",
        stawka="23",
    )
    csv_sprzedazy = cfg.sciezka("eksport") / "rejestr-vat-sprzedaz-2026.csv"
    assert wynik.dowod in csv_sprzedazy.read_text(encoding="utf-8")

    uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=kontekst_testowy("usuniecie"), dowod=wynik.dowod)

    assert wynik.dowod not in csv_sprzedazy.read_text(encoding="utf-8")


def test_eksport_po_zapisie_przywraca_ustawienie_wierszy_polaczenia(spolka):
    """Eksport czyta wiersze rejestru jako `sqlite3.Row`, ale po nim połączenie wraca do ustawienia sprzed operacji.
    Przed poprawką zostawało `Row`, więc kolejne odczyty krotek z tego połączenia przestawały pasować."""
    cfg, conn = spolka
    przed = conn.row_factory

    uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg,
        conn,
        kontekst=kontekst_testowy("raport kasy"),
        data_raportu="2026-12-10",
        brutto="1230,00",
        stawka="23",
    )

    assert conn.row_factory is przed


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
