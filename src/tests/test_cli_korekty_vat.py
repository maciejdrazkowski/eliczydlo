"""Polecenia `korekty-vat` w CLI: odczyty i odmowy na prawdziwym podmiocie JDG.

CLI woła `klienci.polecenia`, tę samą funkcję co okno i strona, więc odmowa z usługi
wychodzi tu jako `ODMOWA` z kodem wyjścia 1, a odczyt jako zdanie o stanie bazy.
Dowody: kod wyjścia i wiersze czytane SELECT-em, nie sam komunikat.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu

_START = date(2027, 1, 1)


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa JDG",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    return wynik.plik_config


def _korekty(plik: Path, *argv: str) -> int:
    return main(["--config", str(plik), "korekty-vat", *argv])


def _zakup_srodka_w_bazie(plik: Path) -> int:
    # Zakup 2024 za 20 000 zł netto i 10 000 zł VAT, prawo 'brak' (przed czynnym VAT), środek trwały.
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="20000.00", vat="10000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="brak", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    return faktura


def test_proporcja_bez_obrotu_w_roku_poprzednim_to_szacunek(jdg, capsys):
    assert _korekty(jdg, "proporcja", "--rok", "2027") == 0

    wyjscie = capsys.readouterr().out
    assert "Proporcja za 2027: szacunkowa (art. 90 ust. 8)" in wyjscie
    assert "Nieodliczony VAT z zakupów roku 2027: 0 zł." in wyjscie


def test_vat26_bez_pojazdow_mowi_wprost(jdg, capsys):
    assert _korekty(jdg, "vat26") == 0

    assert "Nie ma terminów VAT-26." in capsys.readouterr().out


def test_pojazd_na_nieistniejacym_zakupie_to_odmowa_kod_1(jdg, capsys):
    assert _korekty(jdg, "pojazd", "--faktura-zakup", "999", "--numer", "WA00001", "--udzial", "50", "--rodzaj", "nabycie") == 1

    assert "ODMOWA" in capsys.readouterr().out


def test_ulga_na_nieistniejacej_fakturze_to_odmowa_kod_1(jdg, capsys):
    assert _korekty(jdg, "ulga-zle-dlugi", "--faktura-sprzedaz", "999") == 1

    assert "ODMOWA" in capsys.readouterr().out


def test_zmiana_bez_roku_oddania_to_odmowa_bez_wpisu(jdg, capsys):
    faktura = _zakup_srodka_w_bazie(jdg)

    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", str(faktura), "--od", "2026-03-01",
        "--prawo", "pelne", "--nieruchomosc", "nie",
    ) == 1

    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie
    assert "roku oddania" in wyjscie
    cfg = core_config.wczytaj(sciezka_config=jdg)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    finally:
        conn.close()


def test_dane_srodka_zapisuja_wiersz_a_inne_dane_sa_odmowa(jdg, capsys):
    # Zakup 2024 za 20 000 zł netto i 10 000 zł VAT: wartość 30 000 zł, więc rodzaj jest wymagany. Pierwszy zapis idzie,
    # powtórka tych samych danych też, a inny rodzaj to odmowa kodem 1 bez zmiany wiersza.
    faktura = _zakup_srodka_w_bazie(jdg)

    assert _korekty(
        jdg, "dane-srodka", "--faktura-zakup", str(faktura), "--rok-oddania", "2024", "--nieruchomosc", "nie"
    ) == 0
    assert "Dane środka zapisane." in capsys.readouterr().out
    assert _korekty(
        jdg, "dane-srodka", "--faktura-zakup", str(faktura), "--rok-oddania", "2024", "--nieruchomosc", "nie"
    ) == 0
    capsys.readouterr()
    assert _korekty(
        jdg, "dane-srodka", "--faktura-zakup", str(faktura), "--rok-oddania", "2024", "--nieruchomosc", "tak"
    ) == 1
    assert "ODMOWA" in capsys.readouterr().out

    cfg = core_config.wczytaj(sciezka_config=jdg)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute(
            "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchall() == [(2024, 0)]
    finally:
        conn.close()


def test_zmiana_z_rokiem_i_rodzajem_wypisuje_harmonogram_k44(jdg, capsys):
    # Oddany w 2024, VAT 10 000 zł, zmiana w 2026 na pełne: rata 10 000 / 5 = 2000 zł, lata 2026-2028,
    # czyli 3 x 2000 zł w deklaracjach za pierwszy okres 2027, 2028 i 2029 (art. 91 ust. 2 i 3).
    faktura = _zakup_srodka_w_bazie(jdg)

    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", str(faktura), "--od", "2026-03-01",
        "--prawo", "pelne", "--rok-oddania", "2024", "--nieruchomosc", "nie",
    ) == 0

    wyjscie = capsys.readouterr().out
    assert "K_44 2000.00 zł w deklaracji za 2027-01" in wyjscie
    assert "K_44 2000.00 zł w deklaracji za 2028-01" in wyjscie
    assert "K_44 2000.00 zł w deklaracji za 2029-01" in wyjscie
    assert "2030-01" not in wyjscie


def _srodek_pelny_w_bazie(plik: Path) -> int:
    # Zakup w 2024 za 100 000 zł netto i 23 000 zł VAT, odliczony w całości, środek trwały.
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        oznacz_profil_vat(conn)
        faktura = _dodaj_fakture_zakupu(
            conn, netto="100000.00", vat="23000.00", data="2024-06-10", przyjecie_ksef="2024-06-10"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    return faktura


def test_zmiana_na_czesciowe_proporcja_50_wypisuje_k44_z_procentu(jdg, capsys):
    # VAT 23 000 zł odliczony w całości, zmiana w 2026 na 50 %: rata 1/5 × 23 000 × (0,5 − 1) = −2 300 zł
    # w deklaracjach za 2027, 2028 i 2029, tak jak przy zmianie z 'brak' w teście powyżej.
    faktura = _srodek_pelny_w_bazie(jdg)

    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", str(faktura), "--od", "2026-03-01",
        "--prawo", "czesciowe", "--proporcja", "50", "--rok-oddania", "2024", "--nieruchomosc", "nie",
    ) == 0

    wyjscie = capsys.readouterr().out
    assert "K_44 -2300.00 zł w deklaracji za 2027-01" in wyjscie
    assert "K_44 -2300.00 zł w deklaracji za 2028-01" in wyjscie
    assert "K_44 -2300.00 zł w deklaracji za 2029-01" in wyjscie
    assert "2030-01" not in wyjscie


def test_zmiana_z_proporcja_jako_ulamek_bez_procent_to_odmowa_bez_wpisu(jdg, capsys):
    # `0.5` bez znaku % w polu procentowym to pół procenta: program odmawia, zamiast policzyć 0,005.
    faktura = _srodek_pelny_w_bazie(jdg)

    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", str(faktura), "--od", "2026-03-01",
        "--prawo", "czesciowe", "--proporcja", "0.5", "--rok-oddania", "2024", "--nieruchomosc", "nie",
    ) == 1

    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie
    assert "bez znaku %" in wyjscie
    cfg = core_config.wczytaj(sciezka_config=jdg)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    finally:
        conn.close()


def test_zmiana_z_zla_data_to_odmowa_przed_zapisem(jdg, capsys):
    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", "999", "--od", "2027-13-01", "--prawo", "pelne"
    ) == 1

    assert "ODMOWA" in capsys.readouterr().out


def _srodek_do_15000_w_bazie(plik: Path) -> int:
    # Zakup w 2027 za 12 000 zł netto i 2 760 zł VAT, odliczony w całości; wartość początkowa 12 000 zł.
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        oznacz_profil_vat(conn)
        faktura = _dodaj_fakture_zakupu(
            conn, netto="12000.00", vat="2760.00", data="2027-01-15", przyjecie_ksef="2027-01-15"
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne", srodek_trwaly=True)
        conn.commit()
    finally:
        conn.close()
    return faktura


def test_srodek_do_15000_zmiana_wypisuje_jednorazowa_korekte_k44(jdg, capsys):
    # Oddany w 03.2027, zmiana w 10.2027 na czynności zwolnione: korekta w dół o cały VAT, 2 760 zł,
    # w deklaracji za 2027-10 (art. 91 ust. 7b i 7c). Miesiąc oddania podany, bo środka nie ma w ewidencji.
    faktura = _srodek_do_15000_w_bazie(jdg)

    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", str(faktura), "--od", "2027-10-01",
        "--prawo", "brak", "--rok-oddania", "2027", "--miesiac-oddania", "3",
    ) == 0

    wyjscie = capsys.readouterr().out
    assert "K_44 -2760.00 zł w deklaracji za 2027-10" in wyjscie


def test_srodek_do_15000_bez_miesiaca_oddania_to_odmowa(jdg, capsys):
    faktura = _srodek_do_15000_w_bazie(jdg)

    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", str(faktura), "--od", "2027-10-01",
        "--prawo", "brak", "--rok-oddania", "2027",
    ) == 1

    wyjscie = capsys.readouterr().out
    assert "ODMOWA" in wyjscie
    assert "Brak miesiąca oddania" in wyjscie
    cfg = core_config.wczytaj(sciezka_config=jdg)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zmiana_przeznaczenia").fetchone()[0] == 0
    finally:
        conn.close()


def _faktura_zakupu_w_bazie(plik: Path, *, data: str = "2027-01-04") -> int:
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data=data, przyjecie_ksef=data)
        conn.commit()
    finally:
        conn.close()
    return faktura


def _zakup_bez_zrodla_w_bazie(plik: Path) -> int:
    # Zakup 2027 za 1 000 zł netto i 230 zł VAT przy proporcji 50 %. Źródło puste jak wiersz sprzed migracji 0407.
    faktura = _faktura_zakupu_w_bazie(plik)
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        rv.zasilanie_zakup(
            conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
        )
        conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL WHERE faktura_zakupu_id = ?", (faktura,))
        conn.commit()
    finally:
        conn.close()
    return faktura


def _podstawa_w_bazie(plik: Path, faktura: int) -> str | None:
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return conn.execute(
            "SELECT podstawa_czesciowego FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_zrodlo_lista_pokazuje_zakup_bez_zrodla(jdg, capsys):
    faktura = _zakup_bez_zrodla_w_bazie(jdg)

    assert _korekty(jdg, "zrodlo", "lista") == 0

    wyjscie = capsys.readouterr().out
    assert f"#{faktura}" in wyjscie
    assert "VAT 230" in wyjscie


def test_zrodlo_uzupelnij_zapisuje_zrodlo_a_drugi_raz_to_odmowa(jdg, capsys):
    faktura = _zakup_bez_zrodla_w_bazie(jdg)

    assert _korekty(jdg, "zrodlo", "uzupelnij", "--faktura-zakup", str(faktura), "--podstawa", "art90") == 0
    assert _podstawa_w_bazie(jdg, faktura) == "art90"

    assert _korekty(
        jdg, "zrodlo", "uzupelnij", "--faktura-zakup", str(faktura), "--podstawa", "szacunek_ust8"
    ) == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _podstawa_w_bazie(jdg, faktura) == "art90"


def test_pojazd_z_szacunkiem_wypisuje_zrodlo_proporcji(jdg, capsys):
    # Zakup 2027 pojazdu 50 %. Obrotu 2026 nie ma, więc proporcja z art. 90 się nie liczy: szacunek 0,8, odliczenie 0,4.
    faktura = _faktura_zakupu_w_bazie(jdg)

    assert _korekty(
        jdg, "pojazd", "--faktura-zakup", str(faktura), "--numer", "WA00001", "--udzial", "50",
        "--rodzaj", "nabycie", "--szacunek", "0,8",
    ) == 0

    wyjscie = capsys.readouterr().out
    assert "odliczenie 40 % (udział × proporcja art. 90 80 %)" in wyjscie
    assert "szacunek z art. 90 ust. 8" in wyjscie
