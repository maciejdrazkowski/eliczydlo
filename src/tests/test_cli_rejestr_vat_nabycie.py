"""`rejestr-vat nabycie-wnt`, `nabycie-import` i `dowod-wdt` z wiersza poleceń.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Liczby są policzone
w komentarzach testów (1000 EUR x 4,30 = 4300,00 zł, VAT 23 % = 989,00 zł).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from tests.conftest import oznacz_podmiot
from tests.test_cli_rejestr_vat_eksportuj import _uruchom, repo  # noqa: F401  (fixture)
from tests.test_rejestr_vat_nabycie_towarow import _faktura


def _eksport_z_dwiema_pozycjami(repo: Path) -> tuple[int, int, int]:
    # Faktura eksportu w bazie z konfiguracji: pozycje 1000 PLN i 500 PLN, obie na 0 EX.
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        db.migruj(conn)
        oznacz_podmiot(conn)
        faktura = _faktura(
            conn,
            1,
            data="2026-09-15",
            nabywca_nip="123456789",
            kod="US",
            pozycje=(("0 EX", "1000.00"), ("0 EX", "500.00")),
        )
        p1, p2 = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp", (faktura,)
            ).fetchall()
        ]
    finally:
        conn.close()
    return faktura, p1, p2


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
        "--srodek-trwaly", "nie",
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
        "--srodek-trwaly", "nie",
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
        "--kwota", "7400",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]
    assert _uruchom(repo, *argv) == 0
    # Podstawa 7400,00 zł z dokumentu celnego; 23 % = 1702,00 zł.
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
        "--kwota", "7400",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]
    assert _uruchom(repo, *argv_zapis) == 0
    capsys.readouterr()
    assert _uruchom(repo, "rejestr-vat", "nabycie-odliczenie", "--id", "1", "--odliczenie", "brak", "--srodek-trwaly", "nie") == 0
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


def test_stawka_krajowa_na_pozycje_nie_drukuje_none_i_mowi_o_pozycjach(repo, capsys):
    faktura, p1, p2 = _eksport_z_dwiema_pozycjami(repo)
    argv = ["rejestr-vat", "stawka-krajowa", "--faktura", str(faktura), "--cena", "netto", "--pozycja", f"{p1}=23", "--pozycja", f"{p2}=5"]
    assert _uruchom(repo, *argv) == 0
    wyjscie = capsys.readouterr().out
    assert f"Stawki krajowe zapisane dla pozycji faktury id={faktura}." in wyjscie
    assert "None" not in wyjscie


def test_stawka_krajowa_bez_stawki_pokazuje_pozycje_i_nic_nie_zapisuje(repo, capsys):
    faktura, p1, p2 = _eksport_z_dwiema_pozycjami(repo)
    assert _uruchom(repo, "rejestr-vat", "stawka-krajowa", "--faktura", str(faktura)) == 1
    wyjscie = capsys.readouterr().out
    assert f"id={p1} | Dostawa | netto 1000.00 PLN | brak stawki" in wyjscie
    assert f"id={p2} | Dostawa | netto 500.00 PLN | brak stawki" in wyjscie
    assert "Nic nie zapisano" in wyjscie
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0
    finally:
        conn.close()


def test_stawka_krajowa_dla_nieistniejacej_faktury_odmawia(repo, capsys):
    argv = ["rejestr-vat", "stawka-krajowa", "--faktura", "999", "--cena", "netto", "--stawka", "23"]
    assert _uruchom(repo, *argv) == 1
    assert capsys.readouterr().out.startswith("BŁĄD: ")


def test_nabycie_wycofaj_z_wiersza_polecen_zostawia_wpis_ze_sladem(repo, capsys):
    # Import 7400 zł z 05.09.2026 (okres 2026-09), potem wycofanie: wpis zostaje, komunikat mówi które nabycie.
    argv_zapis = [
        "rejestr-vat", "nabycie-import",
        "--dowod", "23PL123456789012ABC",
        "--dostawca", "Shenzhen Parts Ltd",
        "--data-dopuszczenia", "2026-09-05",
        "--kwota", "7400",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
    ]
    assert _uruchom(repo, *argv_zapis) == 0
    capsys.readouterr()

    assert _uruchom(repo, "rejestr-vat", "nabycie-wycofaj", "--id", "1", "--uzasadnienie", "zły dokument") == 0

    assert capsys.readouterr().out.strip() == "Wycofano nabycie id=1 za 2026-09."
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute(
            "SELECT wycofane_dnia, wycofane_uzasadnienie FROM rejestr_vat_nabycie_towarow WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()
    assert wiersz[1] == "zły dokument"
    assert wiersz[0] is not None


def test_nabycie_korekta_z_wiersza_polecen_w_zlozonym_okresie_z_potwierdzeniem(repo, capsys):
    # WNT 1000 EUR z 10.09.2026 po 4,30 (4 300,00 zł, VAT 989,00 zł). JPK za wrzesień złożony. Nota z 25.09.2026 na
    # 200 EUR, przyczyna powstała 20.09 (`nie`): okres korekty to wrzesień, czyli zamknięty. Bez potwierdzenia odmowa
    # i bez wiersza; z potwierdzeniem wiersz za wrzesień: 200 x 4,30 = 860,00 zł, VAT 23 % = 197,80 zł (ujemnie).
    argv_wnt = [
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
        "--srodek-trwaly", "nie",
        "--kurs", "4,30",
        "--tabela", "173/A/NBP/2026",
    ]
    assert _uruchom(repo, *argv_wnt) == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')"
        )
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    argv_korekta = [
        "rejestr-vat", "nabycie-korekta",
        "--id", "1",
        "--dowod", "DE-KOR/2026/1",
        "--data-wystawienia", "2026-09-25",
        "--przyczyna-od-wystawienia", "nie",
        "--data-przyczyny", "2026-09-20",
        "--kwota", "200",
    ]
    assert _uruchom(repo, *argv_korekta) == 1
    assert capsys.readouterr().out.startswith("BŁĄD: ")

    assert _uruchom(repo, *argv_korekta, "--potwierdzam-korekte-jpk") == 0
    wyjscie = capsys.readouterr().out
    assert "Korekta nabycia id=1 zapisana jako wiersz id=2 w okresie 2026-09" in wyjscie
    assert "netto -860.00 zł" in wyjscie
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersze = conn.execute(
            "SELECT id, koryguje_id, okres, dowod, data_obowiazku, data_wystawienia, netto_pln, podatek_pln "
            "FROM rejestr_vat_nabycie_towarow ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [
        (1, None, "2026-09", "DE-FV/2026/9", "2026-09-10", "2026-09-10", "4300.00", "989.00"),
        (2, 1, "2026-09", "DE-KOR/2026/1", "2026-09-20", "2026-09-25", "-860.00", "-197.80"),
    ]


def test_data_zaplaty_z_wiersza_polecen_idzie_do_kolumny_we_wszystkich_trzech_poleceniach(repo, capsys):
    # WNT 1000 EUR po 4,30 (4300,00 zł) zapłacony 30.09.2026 przez `nabycie-wnt --data-zaplaty`. Import 7400 zł złożony
    # z zapłatą 30.09.2026 przez `nabycie-import`. Drugi import bez prawa i bez daty, potem `nabycie-odliczenie` z pełnym
    # prawem i datą 30.09.2026: wiersz dostaje datę zapłaty razem z prawem do odliczenia.
    argv_wnt = [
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
        "--srodek-trwaly", "nie",
        "--kurs", "4,30",
        "--tabela", "173/A/NBP/2026",
        "--data-zaplaty", "2026-09-30",
    ]
    assert _uruchom(repo, *argv_wnt) == 0
    argv_import = [
        "rejestr-vat", "nabycie-import",
        "--dowod", "23PL123456789012ABC",
        "--dostawca", "Shenzhen Parts Ltd",
        "--data-dopuszczenia", "2026-09-05",
        "--kwota", "7400",
        "--stawka", "23",
        "--odliczenie", "pelne",
        "--srodek-trwaly", "nie",
        "--data-zaplaty", "2026-09-30",
    ]
    assert _uruchom(repo, *argv_import) == 0
    argv_bez_prawa = [
        "rejestr-vat", "nabycie-import",
        "--dowod", "23PL123456789099ZZZ",
        "--dostawca", "Shenzhen Parts Ltd",
        "--data-dopuszczenia", "2026-09-05",
        "--kwota", "7400",
        "--stawka", "23",
        "--odliczenie", "brak",
        "--srodek-trwaly", "nie",
    ]
    assert _uruchom(repo, *argv_bez_prawa) == 0
    capsys.readouterr()

    assert _uruchom(
        repo, "rejestr-vat", "nabycie-odliczenie", "--id", "3", "--odliczenie", "pelne",
        "--srodek-trwaly", "nie", "--data-zaplaty", "2026-09-30",
    ) == 0

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersze = conn.execute(
            "SELECT id, rodzaj, prawo_do_odliczenia, data_zaplaty FROM rejestr_vat_nabycie_towarow ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [
        (1, "WNT", "pelne", "2026-09-30"),
        (2, "IMP", "pelne", "2026-09-30"),
        (3, "IMP", "pelne", "2026-09-30"),
    ]


def test_nabycie_wnt_dla_jdg_podaje_jpk_wyslij_a_nie_wysylke_poza_programem(repo, capsys):
    """JDG ze złożonym JPK za 2026-09 dopisuje WNT w tym miesiącu. Program wysyła korektę sam, więc zdanie o korekcie
    ma podawać `jpk wyslij --okres 2026-09`, a nie „wysyła poza programem”. Ręcznie: WNT 1000 EUR × 4,30 = 4300,00 zł
    netto, VAT 23 % = 989,00 zł; tylko treść zdania jest tu sprawdzana."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('inny', 'JPK_V7M', '2026-09', '2026-10-20', 'przyjete', 'recznie')"
        )
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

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
        "--srodek-trwaly", "nie",
        "--kurs", "4,30",
        "--tabela", "173/A/NBP/2026",
    ]
    assert _uruchom(repo, *argv) == 1
    wyjscie = capsys.readouterr().out
    assert "jpk wyslij" in wyjscie
    assert "poza programem" not in wyjscie
