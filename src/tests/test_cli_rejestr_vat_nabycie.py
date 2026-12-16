"""`rejestr-vat nabycie-wnt`, `nabycie-import` i `dowod-wdt` z wiersza poleceń.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Liczby są policzone
w komentarzach testów (1000 EUR x 4,30 = 4300,00 zł, VAT 23 % = 989,00 zł).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.core import db
from tests.test_cli_rejestr_vat_eksportuj import _uruchom, repo  # noqa: F401  (fixture)


def test_nabycie_wnt_z_wiersza_polecen_zapisuje_wiersz_i_pokazuje_kwoty(repo, capsys):
    argv = [
        "rejestr-vat", "nabycie-wnt",
        "--dowod", "DE-FV/2026/9",
        "--dostawca", "Muster GmbH",
        "--kraj", "DE",
        "--nr-vat", "DE123456789",
        "--data-dostawy", "2026-09-10",
        "--data-wystawienia", "2026-09-10",
        "--waluta", "EUR",
        "--kwota", "1000",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--kurs", "4,30",
        "--tabela", "173/A/NBP/2026",
    ]
    assert _uruchom(repo, *argv) == 0
    wyjscie = capsys.readouterr().out
    assert "okres 2026-09" in wyjscie
    assert "4300.00 zł (K_23, K_42)" in wyjscie
    assert "989.00 zł (K_24), do odliczenia 989.00 zł (K_43)" in wyjscie

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT rodzaj, nr_kontrahenta, netto_pln, podatek_pln FROM rejestr_vat_nabycie_towarow"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("WNT", "123456789", "4300.00", "989.00")
    assert Decimal(wiersz[2]) + Decimal(wiersz[3]) == Decimal("5289.00")


def test_nabycie_wnt_bez_numeru_vat_ue_odmawia_bez_zapisu(repo, capsys):
    argv = [
        "rejestr-vat", "nabycie-wnt",
        "--dowod", "US-1",
        "--dostawca", "Acme Inc",
        "--kraj", "US",
        "--nr-vat", "US123456789",
        "--data-dostawy", "2026-09-10",
        "--data-wystawienia", "2026-09-10",
        "--waluta", "USD",
        "--kwota", "1000",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--kurs", "3,70",
        "--tabela", "173/A/NBP/2026",
    ]
    assert _uruchom(repo, *argv) == 1
    assert capsys.readouterr().out.startswith("BŁĄD: ")
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0
    finally:
        conn.close()


def test_nabycie_import_z_wiersza_polecen_idzie_do_k25_k26(repo, capsys):
    argv = [
        "rejestr-vat", "nabycie-import",
        "--dowod", "23PL123456789012ABC",
        "--dostawca", "Shenzhen Parts Ltd",
        "--data-dopuszczenia", "2026-09-05",
        "--waluta", "USD",
        "--kwota", "2000",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--kurs", "3,70",
        "--tabela", "170/A/NBP/2026",
    ]
    assert _uruchom(repo, *argv) == 0
    # 2000 USD x 3,70 = 7400,00 zł; 23 % = 1702,00 zł.
    wyjscie = capsys.readouterr().out
    assert "7400.00 zł (K_25, K_42)" in wyjscie
    assert "1702.00 zł (K_26), do odliczenia 1702.00 zł (K_43)" in wyjscie


def test_nabycie_wnt_bez_odliczenia_nie_zapisuje_wiersza(repo, capsys):
    # Brak prawa do odliczenia to odmowa zapisu, nie wartość domyślna (argparse wymaga wyboru).
    argv = [
        "rejestr-vat", "nabycie-wnt",
        "--dowod", "DE-FV/2026/9",
        "--dostawca", "Muster GmbH",
        "--kraj", "DE",
        "--nr-vat", "DE123456789",
        "--data-dostawy", "2026-09-10",
        "--data-wystawienia", "2026-09-10",
        "--waluta", "EUR",
        "--kwota", "1000",
        "--stawka", "23",
        "--kurs", "4,30",
        "--tabela", "173/A/NBP/2026",
    ]
    with pytest.raises(SystemExit) as koniec:
        _uruchom(repo, *argv)
    assert koniec.value.code == 2
    assert "required: --odliczenie" in capsys.readouterr().err


def test_nabycie_odliczenie_uzupelnia_prawo_wiersza(repo, capsys):
    argv_zapis = [
        "rejestr-vat", "nabycie-import",
        "--dowod", "23PL123456789012ABC",
        "--dostawca", "Shenzhen Parts Ltd",
        "--data-dopuszczenia", "2026-09-05",
        "--waluta", "USD",
        "--kwota", "2000",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--kurs", "3,70",
        "--tabela", "170/A/NBP/2026",
    ]
    assert _uruchom(repo, *argv_zapis) == 0
    capsys.readouterr()
    assert _uruchom(repo, "rejestr-vat", "nabycie-odliczenie", "--id", "1", "--odliczenie", "brak") == 0
    assert "Prawo do odliczenia zapisane dla nabycia id=1: brak." in capsys.readouterr().out
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT prawo_do_odliczenia, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("brak", None)


def test_dowod_wdt_dla_nieistniejacej_faktury_odmawia(repo, capsys):
    argv = [
        "rejestr-vat", "dowod-wdt",
        "--faktura", "999",
        "--rodzaj", "WDT",
        "--data-otrzymania", "2026-10-26",
        "--dokument", "CMR 17/2026",
    ]
    assert _uruchom(repo, *argv) == 1
    assert capsys.readouterr().out.startswith("BŁĄD: ")


def test_stawka_krajowa_dla_nieistniejacej_faktury_odmawia(repo, capsys):
    argv = ["rejestr-vat", "stawka-krajowa", "--faktura", "999", "--stawka", "23"]
    assert _uruchom(repo, *argv) == 1
    assert capsys.readouterr().out.startswith("BŁĄD: ")
