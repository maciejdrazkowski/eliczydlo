"""Testy kpir.model: remanent jako pozycja 1, wpis per faktura, filtr
faktury testowej z api-test, stop art. 9a ust. 3 przy księgowaniu
przychodu, sumy do wyliczenia dochodu."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db, dziennik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.core import stop_9a

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()

def _wstaw_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    sprzedawca_nazwa: str,
    sprzedawca_nip: str = "1112223344",
    netto: float = 1000.00,
    data_wystawienia: str = "2026-07-20",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, ?, '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (
            nr_ksef,
            f"FV/{nr_ksef}",
            sprzedawca_nip,
            sprzedawca_nazwa,
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            netto,
            round(netto * 0.23, 2),
            round(netto * 1.23, 2),
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)

# --- Remanent jako pozycja 1 ---

def test_remanent_zerowy_dopuszczalny_jako_pozycja_1(conn: sqlite3.Connection):
    wpis_id = kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert wpis["lp"] == 1
    assert wpis["zrodlo_typ"] == "remanent_poczatkowy"
    assert kpir_model.czy_remanent_istnieje(conn, 2026)

def test_wpis_bez_remanentu_jest_zablokowany(conn: sqlite3.Connection):
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef="K1", sprzedawca_nazwa="Firma X")
    with pytest.raises(kpir_model.KpirError):
        kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-07")

def test_remanent_drugi_raz_dla_tego_samego_roku_to_blad(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    with pytest.raises(ValueError):
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("100")
        )

# --- Filtr syntetycznej faktury testowej z api-test ---

def test_faktura_testowa_seed_jest_odfiltrowana(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="SEED-1", sprzedawca_nazwa=kpir_model.NAZWA_SPRZEDAWCY_TESTOWEGO
    )
    wynik = kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-07")
    assert wynik is None
    liczba_wpisow = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    assert liczba_wpisow == 0

def test_faktura_prawdziwa_ksiegowana_normalnie(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="K2", sprzedawca_nazwa="Prawdziwy Dostawca", netto=1000.00
    )
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(
        conn, faktura_id, miesiac="2026-07", kolumna_kosztu="15"
    ).wpis_id
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert wpis["lp"] == 2  # 1 = remanent
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("1000.0")
    assert Decimal(wpis["kol16_razem_wydatki"]) == Decimal("1000.0")
    assert Decimal(wpis["kol12_zakup_towarow"]) == Decimal("0")
    assert wpis["kol3_nr_ksef"] == "K2"
    assert wpis["kol5_id_podatkowy_kraj"] == "PL1112223344"
    assert wpis["kol6_nazwa"] is None  # reguła 5-7: kol.5 wypełnione -> 6/7 puste

def test_zaksiegowanie_ustawia_status_ksiegowania_zaksiegowana(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="K-STATUS", sprzedawca_nazwa="Dostawca Status", netto=500.00
    )
    conn.row_factory = sqlite3.Row
    przed = conn.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert przed["status_ksiegowania"] == "niezaksiegowana"

    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-07")

    po = conn.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert po["status_ksiegowania"] == "zaksiegowana"

def test_powtorne_zaksiegowanie_tej_samej_faktury_zablokowane(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="K-DUP", sprzedawca_nazwa="Dostawca Duplikat", netto=500.00
    )
    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-07")

    with pytest.raises(kpir_model.KpirError):
        kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-07")

    liczba_wpisow = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()[0]
    assert liczba_wpisow == 1

def test_koszty_ubocze_zakupu_nie_wchodza_do_kol16(conn: sqlite3.Connection):
    # Ręcznie: kolumna_kosztu='12' (zakup towarów) -> kol.16 (Razem
    # wydatki) MUSI wyjść 0, bo kol.16 = kol.14+kol.15, a obie są zerowe.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura_id = _wstaw_fakture_zakupu(
        conn, nr_ksef="K3", sprzedawca_nazwa="Hurtownia", netto=2000.00
    )
    wpis_id = kpir_model.zaksieguj_fakture_zakupu(
        conn, faktura_id, miesiac="2026-07", kolumna_kosztu="12"
    ).wpis_id
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol12_zakup_towarow"]) == Decimal("2000.0")
    assert Decimal(wpis["kol16_razem_wydatki"]) == Decimal("0")

# --- Stop art. 9a ust. 3 przy księgowaniu przychodu ---

def test_ksiegowanie_przychodu_na_pracodawce_bez_potwierdzenia_blokuje(
    conn: sqlite3.Connection,
):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    with pytest.raises(stop_9a.PodatkiError):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1234567890",
            nazwa_kontrahenta="Były Pracodawca sp. z o.o.",
            opis="Usługa programistyczna",
            kwota_netto=Decimal("5000"),
            nip_pracodawcow=["1234567890"],
            potwierdzono_9a=False,
        )
    # Zablokowane księgowanie NIE zostawia żadnego wiersza.
    liczba = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchone()[0]
    assert liczba == 0

def test_ksiegowanie_przychodu_na_pracodawce_z_potwierdzeniem_przechodzi(
    conn: sqlite3.Connection,
):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wpis_id = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Były Pracodawca sp. z o.o.",
        opis="Usługa spoza zakresu etatu",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=["1234567890"],
        potwierdzono_9a=True,
    )
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol11_razem_przychod"]) == Decimal("5000")

    wpisy_dziennika = dziennik.wpisy(conn, encja="kpir_wpis")
    ostatni = [w for w in wpisy_dziennika if w["operacja"] == "ksiegowanie_przychodu"][-1]
    assert '"potwierdzono_9a": true' in ostatni["dane_po"]
    assert '"byl_na_liscie_pracodawcow": true' in ostatni["dane_po"]

def test_ksiegowanie_przychodu_na_zwyklego_kontrahenta_nie_wymaga_potwierdzenia(
    conn: sqlite3.Connection,
):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wpis_id = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9998887766",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa programistyczna",
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=["1234567890"],
        potwierdzono_9a=False,
    )
    assert wpis_id is not None

# --- Miesiąc KPiR: RRRR-MM z dwucyfrową liczbą miesięcy (C154#1) ---

def _liczba_wpisow(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]


@pytest.mark.parametrize("miesiac", ["2026-3", "2026-13", "2026-00", "2026/03", "26-03", "2026-03 "])
def test_przychod_ze_zlym_miesiacem_nie_wchodzi_do_kpir(conn: sqlite3.Connection, miesiac: str):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    przed = _liczba_wpisow(conn)
    with pytest.raises(KpirError) as blad:
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=date(2026, 3, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="9998887766",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Usługa",
            kwota_netto=Decimal("10000"),
            nip_pracodawcow=[],
        )
    assert blad.value.kod == "kpir.miesiac_format"
    assert _liczba_wpisow(conn) == przed


def test_przychod_z_poprawnym_miesiacem_sumuje_sie_w_tym_miesiacu(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9998887766",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=[],
    )
    assert kpir_model.suma_przychodu(conn, "2026-03") == Decimal("10000")


def test_przychod_z_miesiacem_z_innego_roku_odmawia(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    przed = _liczba_wpisow(conn)
    with pytest.raises(KpirError) as blad:
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2025-12",
            data_zdarzenia=date(2025, 12, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta="9998887766",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Usługa",
            kwota_netto=Decimal("10000"),
            nip_pracodawcow=[],
        )
    assert blad.value.kod == "kpir.miesiac_inny_rok"
    assert _liczba_wpisow(conn) == przed


def test_zakup_ze_zlym_miesiacem_nie_wchodzi_do_kpir(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    faktura = _wstaw_fakture_zakupu(
        conn, nr_ksef="ZK-M1", sprzedawca_nazwa="Dostawca M", netto=1000.00
    )
    przed = _liczba_wpisow(conn)
    with pytest.raises(KpirError) as blad:
        kpir_model.zaksieguj_fakture_zakupu(conn, faktura, miesiac="2026-3", kolumna_kosztu="15")
    assert blad.value.kod == "kpir.miesiac_format"
    assert _liczba_wpisow(conn) == przed


# --- Sumy do wyliczenia dochodu (syntetyczny miesiąc) ---

def test_sumy_miesiaca_zgodne_z_recznym_wyliczeniem(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    # 2 przychody: 5000 + 3000 = 8000
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent A",
        opis="Usługa 1",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="2222222222",
        nazwa_kontrahenta="Kontrahent B",
        opis="Usługa 2",
        kwota_netto=Decimal("3000"),
        nip_pracodawcow=[],
    )
    # 2 zakupy: kol.15 = 1000, kol.12 = 2000 (podpięte pod różne kolumny)
    f1 = _wstaw_fakture_zakupu(
        conn, nr_ksef="ZK1", sprzedawca_nazwa="Dostawca 1", netto=1000.00
    )
    f2 = _wstaw_fakture_zakupu(
        conn, nr_ksef="ZK2", sprzedawca_nazwa="Dostawca 2", netto=2000.00
    )
    kpir_model.zaksieguj_fakture_zakupu(conn, f1, miesiac="2026-08", kolumna_kosztu="15")
    kpir_model.zaksieguj_fakture_zakupu(conn, f2, miesiac="2026-08", kolumna_kosztu="12")

    # Ręcznie: przychód = 5000 + 3000 = 8000.
    assert kpir_model.suma_przychodu(conn, "2026-08") == Decimal("8000")
    # Ręcznie: koszty do dochodu = kol.12(2000) + kol.13(0) + kol.16(1000, wyłącznie z kol.15) = 3000.
    assert kpir_model.suma_kosztow_do_dochodu(conn, "2026-08") == Decimal("3000")


# --- NIP kontrahenta przychodu: kol. 5 to PL + dziesięć cyfr (C036#6) ---

def test_przychod_nip_z_kreskami_ksieguje_sie_jako_dziesiec_cyfr(conn: sqlite3.Connection):
    # 123-456-32-18 to 1234563218 po zdjęciu kresek: kol. 5 ma być PL1234563218, nie PL123-456-32-18.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wpis_id = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="123-456-32-18",
        nazwa_kontrahenta="Kontrahent",
        opis="Usługa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    kol5 = conn.execute(
        "SELECT kol5_id_podatkowy_kraj FROM kpir_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()[0]
    assert kol5 == "PL1234563218"


@pytest.mark.parametrize("nip", ["12345632", "123-456-32-1X", "PL1234563218", "123 456 32 18 00"])
def test_przychod_nip_polskiego_kontrahenta_innej_postaci_odmawia_przed_zapisem(
    conn: sqlite3.Connection, nip: str
):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    przed = _liczba_wpisow(conn)
    with pytest.raises(KpirError) as blad:
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac="2026-08",
            data_zdarzenia=date(2026, 8, 20),
            kraj_kontrahenta="PL",
            nip_kontrahenta=nip,
            nazwa_kontrahenta="Kontrahent",
            opis="Usługa",
            kwota_netto=Decimal("1000.00"),
            nip_pracodawcow=[],
        )
    assert blad.value.kod == "kpir.nip_kontrahenta_zly"
    assert _liczba_wpisow(conn) == przed
