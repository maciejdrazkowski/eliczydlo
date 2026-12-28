"""Testy `bank.eksport` — determinizm i format CSV,
ten sam wzorzec co `test_rejestr_vat_eksport.py`/`test_eksport.py`."""

from __future__ import annotations

import csv
from decimal import Decimal

import pytest

from eliczydlo.bank import eksport as bank_eksport
from eliczydlo.bank import model as bank_model
from eliczydlo.core import db


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dodaj_pozycje(conn, **nadpisania) -> int:
    domyslne = dict(
        rachunek_wlasny="PL0",
        data_waluty="2026-09-05",
        kwota=Decimal("1230.00"),
        opis="Zaplata FV/2026/1",
        zrodlo_pliku="test.sta",
        typ_zrodla="mt940",
    )
    domyslne.update(nadpisania)
    pozycja = bank_model.PozycjaWyciagu(**domyslne)
    raport = bank_model.importuj(conn, [pozycja])
    return raport.zaimportowane[0]


def test_naglowek_i_wiersz(conn, tmp_path):
    pozycja_id = _dodaj_pozycje(
        conn, saldo_po=Decimal("4500.00"), data_ksiegowania="2026-09-07", kontrahent_nazwa="Dostawca Sp. z o.o."
    )
    sciezka = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "wyciagi.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        czytnik = csv.DictReader(f)
        wiersze = list(czytnik)
        naglowek = czytnik.fieldnames
    assert naglowek == [
        "id", "rachunek_wlasny", "data_waluty", "data_ksiegowania", "kwota", "saldo_po", "opis",
        "kontrahent_nazwa", "kontrahent_rachunek", "nr_referencyjny_banku", "zrodlo_pliku", "typ_zrodla",
        "faktura_sprzedazy_id", "faktura_zakupu_id", "pewnosc_dopasowania", "przydzialy",
    ]
    # Każda kolumna z własnej wartości: kwota nie jest saldem, a puste pola to "", nie None.
    assert wiersze == [
        {
            "id": str(pozycja_id),
            "rachunek_wlasny": "PL0",
            "data_waluty": "2026-09-05",
            "data_ksiegowania": "2026-09-07",
            "kwota": "1230.00",
            "saldo_po": "4500.00",
            "opis": "Zaplata FV/2026/1",
            "kontrahent_nazwa": "Dostawca Sp. z o.o.",
            "kontrahent_rachunek": "",
            "nr_referencyjny_banku": "",
            "zrodlo_pliku": "test.sta",
            "typ_zrodla": "mt940",
            "faktura_sprzedazy_id": "",
            "faktura_zakupu_id": "",
            "pewnosc_dopasowania": "",
            "przydzialy": "",
        }
    ]
    assert "\r" not in sciezka.read_text(encoding="utf-8")


def test_wplata_rozdzielona_na_faktury_ma_przydzialy_w_wierszu(conn, tmp_path):
    from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

    pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("3000.00"))
    faktura_1 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-08-25", pozycje=(("23", "813.01", "186.99"),))
    faktura_2 = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-08-26", pozycje=(("23", "1626.02", "373.98"),))
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, ?)",
        (pozycja_id, faktura_1, 100000),
    )
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, ?, ?)",
        (pozycja_id, faktura_2, 200000),
    )
    conn.commit()

    sciezka = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "wyciagi.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))

    assert wiersze[0]["przydzialy"] == f"sprzedaz:{faktura_1}:1000.00;sprzedaz:{faktura_2}:2000.00"
    assert wiersze[0]["faktura_sprzedazy_id"] == ""


def test_filtruje_po_roku(conn, tmp_path):
    _dodaj_pozycje(conn, data_waluty="2025-12-20", saldo_po=None)
    pozycja_2026 = _dodaj_pozycje(conn, data_waluty="2026-01-05")

    sciezka = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "wyciagi-2026.csv")
    with sciezka.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))
    # Pozycja z 2025 odpada, zostaje dokładnie ta z 2026 roku (po id i dacie waluty).
    assert [(w["id"], w["data_waluty"]) for w in wiersze] == [(str(pozycja_2026), "2026-01-05")]


def test_puste_pola_sa_pustym_stringiem_nie_none(conn, tmp_path):
    _dodaj_pozycje(conn, kontrahent_nazwa=None, kontrahent_rachunek=None)
    sciezka = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "wyciagi.csv")
    tresc = sciezka.read_text(encoding="utf-8")
    assert "None" not in tresc


def test_deterministyczny_bajt_w_bajt(conn, tmp_path):
    _dodaj_pozycje(conn, kwota=Decimal("1230.00"))
    _dodaj_pozycje(conn, kwota=Decimal("-500.00"), data_waluty="2026-09-06")

    sciezka1 = tmp_path / "a.csv"
    sciezka2 = tmp_path / "b.csv"
    bank_eksport.eksportuj_wyciagi(conn, 2026, sciezka1)
    bank_eksport.eksportuj_wyciagi(conn, 2026, sciezka2)
    assert sciezka1.read_bytes() == sciezka2.read_bytes()


def test_sortowanie_po_dacie_waluty_i_id(conn, tmp_path):
    id1 = _dodaj_pozycje(conn, data_waluty="2026-09-10")
    id2 = _dodaj_pozycje(conn, data_waluty="2026-09-01", saldo_po=Decimal("1.00"))

    sciezka = bank_eksport.eksportuj_wyciagi(conn, 2026, tmp_path / "wyciagi.csv")
    linie = sciezka.read_text(encoding="utf-8").splitlines()[1:]
    pierwsze_id = int(linie[0].split(",")[0])
    assert pierwsze_id == id2  # wcześniejsza data_waluty pierwsza
