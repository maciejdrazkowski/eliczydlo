"""Testy kpir.srodki_trwale: amortyzacja liniowa, odpis do KPIR kol. 15,
ewidencja osobna od remanentu."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from eliczydlo.core import db, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.bledy import KpirError
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()

def test_odpis_miesieczny_liniowy_reczne_wyliczenie():
    # Ręcznie: wartość początkowa 12 000 zł, stawka roczna 20% (KŚT
    # typowa dla sprzętu) -> odpis roczny = 12000 * 0.20 = 2400,00 zł;
    # odpis miesięczny = 2400 / 12 = 200,00 zł dokładnie.
    wynik = srodki_trwale.odpis_miesieczny(Decimal("12000"), Decimal("0.20"))
    assert wynik == Decimal("200.00")

def test_odpis_miesieczny_zaokragla_do_pelnych_groszy():
    # Ręcznie: 1000 * 0.14 = 140,00; 140,00 / 12 = 11,6666... ->
    # zaokrąglenie ROUND_HALF_UP do grosza = 11,67.
    wynik = srodki_trwale.odpis_miesieczny(Decimal("1000"), Decimal("0.14"))
    assert wynik == Decimal("11.67")

def test_przyjecie_i_zaksiegowanie_odpisu(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")

    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("200.00")
    assert Decimal(wpis["kol16_razem_wydatki"]) == Decimal("200.00")
    assert wpis["zrodlo_typ"] == "odpis_amortyzacyjny"

def test_zbycie_z_rata_w_otwartym_miesiacu_odmawia(conn: sqlite3.Connection):
    # Ręcznie: 12 000 zł × 20 % / 12 = 200,00 zł na miesiąc. Raty za sierpień i wrzesień 2026 są w planie,
    # żadna nie jest zaksięgowana, a oba miesiące są otwarte, więc zbycie 20.09.2026 musi odmówić.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn,
            srodek_id,
            data_zbycia=date(2026, 9, 20),
            przyczyna="S",
            dokument="FV 1/09/2026",
            przychod=Decimal("15000"),
        )
    assert blad.value.kod == "kpir.zbycie_niemozliwe"
    assert "2026-08, 2026-09" in str(blad.value)


def test_zbycie_po_zamknietym_miesiacu_z_luka_liczy_odpisy_dokonane(conn: sqlite3.Connection):
    # Luka w zamkniętym miesiącu: sierpień 2026 zamknięty bez raty. Zamknięcie jeszcze nie sprawdza rat
    # (dla następnego), więc stan wstawiono wprost. Ręcznie: 12 000 zł × 20 % / 12 = 200,00 zł.
    # Zaksięgowana tylko rata za wrzesień: 200,00 zł. Wartość niezamortyzowana = 12 000 − 200 = 11 800 zł
    # (suma odpisów DOKONANYCH, art. 23 ust. 1 pkt 1). Rata sierpniowa przepada, zbycie nie jest blokowane.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir, wersja_regul) "
        "VALUES ('2026-08', 'stan sprzed poprawki', 'test')"
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    wynik = srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="FV 1/09/2026",
        przychod=Decimal("15000"),
    )
    assert wynik.wartosc_niezamortyzowana == Decimal("11800")
    assert wynik.kpir_wpis_id is not None


def test_podwojny_odpis_za_ten_sam_miesiac_zablokowany(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    with pytest.raises(srodki_trwale.KpirError):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")

def test_srodek_trwaly_nie_wchodzi_do_remanentu(conn: sqlite3.Connection):
    # Przyjęcie środka trwałego NIE tworzy wpisu w tabeli remanent —
    # to dwie osobne ewidencje.
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Wiertarka",
        kst="8",
        data_przyjecia=date(2026, 7, 20),
        wartosc_poczatkowa=Decimal("3000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    liczba_remanentow = conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0]
    assert liczba_remanentow == 1  # tylko remanent początkowy z fixture

# --- widok (ekran Środki trwałe) ---

def test_wszystkie_srodki_trwale_pusta_ewidencja(conn: sqlite3.Connection):
    assert srodki_trwale.wszystkie_srodki_trwale(conn) == ()

def test_wszystkie_srodki_trwale_liczy_dotychczasowe_odpisy_i_netto(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")

    wiersze = srodki_trwale.wszystkie_srodki_trwale(conn)

    assert len(wiersze) == 1
    w = wiersze[0]
    assert w.id == srodek_id
    assert w.nazwa == "Laptop roboczy"
    assert w.odpis_miesieczny == Decimal("200.00")
    assert w.dotychczasowe_odpisy == Decimal("200.00")
    assert w.wartosc_netto == Decimal("11800.00")

def test_liczba_rat_pelny_podzial_bez_reszty():
    # 12000 * 0.20 / 12 = 200,00 dokładnie; 12000 / 200 = 60 rat.
    assert srodki_trwale.liczba_rat(Decimal("12000"), Decimal("0.20")) == 60

def test_liczba_rat_z_niepelna_ostatnia_rata():
    # 1000 * 0.14 = 140,00; rata = 11,67 (zaokrąglenie w górę o grosz
    # w każdej racie) -> 85 pełnych rat (85*11,67=991,95) + jedna
    # niepełna reszta (8,05) = 86 rat.
    liczba = srodki_trwale.liczba_rat(Decimal("1000"), Decimal("0.14"))
    assert liczba == 86

def test_plan_odpisow_brak_srodka_rzuca_value_error(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        srodki_trwale.plan_odpisow(conn, 999)

def test_plan_odpisow_oznacza_zaksiegowane_i_planowane(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")

    plan = srodki_trwale.plan_odpisow(conn, srodek_id)

    assert len(plan) == 60
    # Środek przyjęty 2026-07-15, więc plan zaczyna się od SIERPNIA:
    # amortyzacja idzie od pierwszego miesiąca następującego po miesiącu
    # wprowadzenia do ewidencji (art. 22h ust. 1 pkt 1 ustawy o PIT).
    # Miesiąca przyjęcia w planie nie ma wcale.
    assert plan[0].miesiac == "2026-08"
    assert plan[-1].miesiac == "2031-07"

    pozycja_sierpien = next(p for p in plan if p.miesiac == "2026-08")
    assert pozycja_sierpien.zaksiegowany is True
    assert pozycja_sierpien.kpir_wpis_id == wpis_id
    assert pozycja_sierpien.kwota == Decimal("200.00")

    # Suma wszystkich rat planu (zaksięgowanych i planowanych) równa się
    # dokładnie wartości początkowej — ostatnia rata jest resztą, nie
    # nadwyżką.
    suma = sum((p.kwota for p in plan), Decimal("0"))
    assert suma == Decimal("12000.00")

def test_odpis_za_miesiac_przyjecia_jest_odmowa(conn: sqlite3.Connection):
    # Art. 22h ust. 1 pkt 1 ustawy o PIT: odpisów dokonuje się "począwszy
    # od pierwszego miesiąca następującego po miesiącu, w którym ten
    # środek [...] wprowadzono do ewidencji". Miesiąc przyjęcia raty nie
    # ma, choćby przyjęcie wypadło pierwszego dnia miesiąca.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 1),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    with pytest.raises(srodki_trwale.KpirError):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-07")

    # A miesiąc później już wolno.
    assert srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08") > 0

def test_odpis_po_ostatniej_racie_jest_odmowa(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert plan[-1].miesiac == "2031-07"

    with pytest.raises(srodki_trwale.KpirError):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2031-08")

def test_ostatnia_rata_jest_reszta_a_nie_pelnym_odpisem(conn: sqlite3.Connection):
    # 500 * 20 % / 12 = 8,333... -> rata 8,33. Sześćdziesiąt pełnych rat daje 499,80 zł, zostaje 0,20 zł.
    # Plan kończy się resztą 0,20 zł (61. rata), a nie pełną ratą 8,33 (61 pełnych rat dałoby 508,13 zł).
    # Plan musi zamknąć się dokładnie na 500,00, a `zaksieguj_odpis` musi brać RATĘ Z PLANU.
    # Stawka 20 % jest w Wykazie dla KŚT 8 (pełny wiersz), więc przyjęcie jej nie jest odmową.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Drukarka",
        kst="8",
        data_przyjecia=date(2026, 1, 20),
        wartosc_poczatkowa=Decimal("500"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert len(plan) == 61
    assert plan[0].miesiac == "2026-02"
    assert plan[-2].kwota == Decimal("8.33")
    assert plan[-1].miesiac == "2031-02"
    assert plan[-1].kwota == Decimal("0.20")
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("500.00")

    # Ostatnia rata (61., 2031-02) wypada w 2031 r., więc do jej zaksięgowania potrzeba
    # remanentu tego roku — tu chodzi o kwotę, nie o kompletność ksiąg.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2031, data_spisu=date(2031, 1, 1), wartosc=Decimal("0")
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2031-02")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("0.20")


# Budynki i lokale mieszkalne nie podlegają amortyzacji (art. 22c pkt 2 ustawy o PIT), więc
# program ich nie przyjmuje, nawet z jawnie podaną stawką, i nie liczy dla nich odpisu.
# Ręcznie: 500 000 zł * 2,5 % = 12 500,00 zł rocznie, czyli 1 041,67 zł miesięcznie, to koszt,
# którego program wcześniej nie odmawiał (przed poprawką test przyjmował środek).
# KST 110 nie jest tu, bo to placówka opiekuńczo-wychowawcza, a nie mieszkalny budynek: ma własne potwierdzenie.
@pytest.mark.parametrize("kst", ["111", "122"])
def test_budynek_lub_lokal_mieszkalny_nie_przyjmuje_sie_do_ewidencji(conn: sqlite3.Connection, kst: str):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            nazwa="Mieszkanie wynajmowane",
            kst=kst,
            data_przyjecia=date(2026, 7, 15),
            wartosc_poczatkowa=Decimal("500000"),
            stawka_amortyzacji_roczna=Decimal("0.025"),
        )
    assert blad.value.kod == "kpir.kst_nieamortyzowany"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_lokal_niemieszkalny_bez_potwierdzenia_jest_odmowa(conn: sqlite3.Connection):
    # KŚT 121 to lokal niemieszkalny z Wykazu, ale symbol nie mówi, czy lokal nie jest mieszkalny,
    # więc bez potwierdzenia (art. 22c pkt 2) program odmawia i nic nie zapisuje.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            nazwa="Lokal biurowy",
            kst="121",
            data_przyjecia=date(2026, 7, 15),
            wartosc_poczatkowa=Decimal("500000"),
            stawka_amortyzacji_roczna=Decimal("0.025"),
        )
    assert blad.value.kod == "kpir.budynek_bez_potwierdzenia"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_lokal_niemieszkalny_z_potwierdzeniem_przyjmuje_sie_z_podana_stawka(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Lokal biurowy",
        kst="121",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("500000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
        potwierdzam_niemieszkalny=True,
    )
    assert srodek_id > 0


def test_przyjecie_110_bez_potwierdzenia_placowki_jest_odmowa(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            nazwa="Placówka",
            kst="110",
            data_przyjecia=date(2026, 7, 15),
            wartosc_poczatkowa=Decimal("500000"),
            stawka_amortyzacji_roczna=Decimal("0.025"),
        )
    assert blad.value.kod == "kpir.placowka_bez_potwierdzenia"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_odpis_dla_starego_wiersza_110_bez_potwierdzenia_jest_odmowa(conn: sqlite3.Connection):
    # Wiersz sprzed migracji 0351: środek przyjęty pod KST 491, potem symbol zmieniony na 110. Nie ma
    # potwierdzenia placówki, więc odpis nie wchodzi do KPiR, a komunikat mówi, jak potwierdzić.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Dom",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("500000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
    )
    conn.execute("UPDATE srodek_trwaly SET kst = '110' WHERE id = ?", (srodek_id,))
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.placowka_bez_potwierdzenia"
    assert "--potwierdzam-placowke" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0


# Ręcznie: 500 000 zł × 2,5 % = 12 500,00 zł rocznie, czyli 1 041,67 zł miesięcznie (1041,666… zaokrąglone do grosza).
def test_placowka_110_z_potwierdzeniem_zapisuje_flage_i_daje_odpis(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Placówka",
        kst="110",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("500000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
        potwierdzam_placowke=True,
    )
    flaga = conn.execute("SELECT potwierdzenie_placowki FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    assert flaga[0] == 1

    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("1041.67")


def test_uzupelnienie_potwierdza_placowke_starego_wiersza_i_odpis_idzie(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Dom",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("500000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
    )
    conn.execute("UPDATE srodek_trwaly SET kst = '110' WHERE id = ?", (srodek_id,))
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.placowka_bez_potwierdzenia"

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, potwierdzam_placowke=True)
    flaga = conn.execute("SELECT potwierdzenie_placowki FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    assert flaga[0] == 1

    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 1


def test_potwierdzenie_placowki_przy_innym_symbolu_jest_odmowa(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Maszyna",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, potwierdzam_placowke=True)
    assert blad.value.kod == "kpir.placowka_nie_110"
    flaga = conn.execute("SELECT potwierdzenie_placowki FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
    assert flaga[0] is None


def test_wykaz_darowizny_podaje_zero_wydatkow_a_nie_wartosc_poczatkowa(conn: sqlite3.Connection):
    # Ręcznie: darowizna składnika o wartości początkowej (rynkowej) 40 000 zł, wydatki na nabycie 0 zł.
    # Wykaz ma podać wydatki 0, a nie 40 000: wartość początkowa nie jest wydatkiem (art. 24 ust. 3a PIT).
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Darowany ciągnik", "491", date(2026, 3, 1), Decimal("40000"), Decimal("0.20"),
        data_nabycia=date(2026, 2, 20), sposob_nabycia="D",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, wydatki_nabycia=Decimal("0"))

    wykaz = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))

    assert [(w.nazwa, w.wydatki, w.wartosc_poczatkowa) for w in wykaz] == [
        ("Darowany ciągnik", Decimal("0"), Decimal("40000")),
    ]


def test_wykaz_bez_wydatkow_nabycia_odmawia_zamiast_podstawiac_wartosc(conn: sqlite3.Connection):
    # Składnik bez wpisanych wydatków: program nie wie, czy był kupiony, więc nie zgaduje z wartości początkowej.
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2026, 3, 1), Decimal("12000"), Decimal("0.20"),
        data_nabycia=date(2026, 2, 20),
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))
    assert blad.value.kod == "kpir.wykaz_brak_wydatkow_nabycia"
    assert "'Laptop'" in str(blad.value)


def test_uzupelnienie_wydatkow_odblokowuje_wykaz(conn: sqlite3.Connection):
    # Ręcznie: zakup za 12 000 zł plus 300 zł transportu, wydatki na nabycie 12 300 zł.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2026, 3, 1), Decimal("12300"), Decimal("0.20"),
        data_nabycia=date(2026, 2, 20),
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, wydatki_nabycia=Decimal("12300"))

    wykaz = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))

    assert [w.wydatki for w in wykaz] == [Decimal("12300")]
    wpis = conn.execute(
        "SELECT wydatki_nabycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()
    assert wpis[0] == "12300"


# --- usługi KPiR: data zakończenia, odpis za przyszły miesiąc, storno odpisu ---


def _cfg(tmp_path, zakonczenie: date | None = None) -> Konfiguracja:
    dzialalnosc = {"data_rozpoczecia": date(2026, 1, 1)}
    if zakonczenie is not None:
        dzialalnosc["data_zakonczenia"] = zakonczenie
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski", "data_urodzenia": "1990-01-01", "email": "t@example.com"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
            "jpk": {"kod_urzedu_skarbowego": "0202", "kwota_przychodu_2024": "50000.00"},
        },
    )


def _ustaw_zegar(monkeypatch, dzien: datetime) -> None:
    monkeypatch.setattr(zegar, "teraz", lambda: dzien)


def test_odpis_za_miesiac_po_zakonczeniu_dzialalnosci_jest_odmowa(conn, tmp_path, monkeypatch):
    # Ręcznie: 12 000 zł × 20 % / 12 = 200,00 zł miesięcznie. Działalność kończy się 30.09.2027, odpis za
    # listopad 2027 wszedłby do KPiR po zakończeniu. Zegar stoi na 1.12.2027, więc o odmowie decyduje data zakończenia.
    _ustaw_zegar(monkeypatch, datetime(2027, 12, 1, 12, 0, tzinfo=timezone.utc))
    cfg = _cfg(tmp_path, zakonczenie=date(2027, 9, 30))
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Licencja", "491", date(2027, 3, 10), Decimal("12000"), Decimal("0.20")
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_odpis_i_eksportuj(
            cfg, conn, srodek_id, "2027-11", kontekst=kontekst_testowy("odpis po zakończeniu")
        )

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0


def test_zbycie_po_zakonczeniu_dzialalnosci_jest_odmowa(conn, tmp_path, monkeypatch):
    # Ręcznie: zbycie 15.11.2027 po zakończeniu 30.09.2027 musi odmówić, zanim cokolwiek zapisze.
    _ustaw_zegar(monkeypatch, datetime(2027, 12, 1, 12, 0, tzinfo=timezone.utc))
    cfg = _cfg(tmp_path, zakonczenie=date(2027, 9, 30))
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Licencja", "491", date(2027, 3, 10), Decimal("12000"), Decimal("0.20")
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zbadz_skladnik_i_eksportuj(
            cfg,
            conn,
            srodek_id,
            kontekst=kontekst_testowy("zbycie po zakończeniu"),
            data_zbycia=date(2027, 11, 15),
            przyczyna="S",
            dokument="FV 1/2027",
            przychod=Decimal("500"),
        )

    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None


def test_odpis_za_przyszly_miesiac_jest_odmowa(conn, tmp_path, monkeypatch):
    # Ręcznie: 12 000 zł × 20 % / 12 = 200,00 zł. Dziś 15.03.2026, więc odpis za grudzień 2026 jest z przyszłości.
    _ustaw_zegar(monkeypatch, datetime(2026, 3, 15, 12, 0, tzinfo=timezone.utc))
    cfg = _cfg(tmp_path)
    oznacz_podmiot(conn)
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Licencja", "491", date(2026, 2, 10), Decimal("12000"), Decimal("0.20")
    )

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_odpis_i_eksportuj(
            cfg, conn, srodek_id, "2026-12", kontekst=kontekst_testowy("odpis z przyszłości")
        )

    assert blad.value.kod == "kpir.odpis_przyszly_miesiac"
    assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0


def test_storno_odpisu_za_przyszly_miesiac_zwalnia_plan_i_odblokowuje_zbycie(conn, tmp_path, monkeypatch):
    # Ręcznie: 12 000 zł × 20 % / 12 = 200,00 zł za miesiąc. Odpis za marzec 2026 zostaje. Odpis za grudzień 2026,
    # wpisany przed poprawką, ma storno: kol. 15 za grudzień dają 200,00 − 200,00 = 0,00 zł. Zbycie 31.03.2026
    # ma wartość niezamortyzowaną 12 000 − 200 = 11 800 zł i nie trafia na odpis za grudzień.
    _ustaw_zegar(monkeypatch, datetime(2026, 3, 15, 12, 0, tzinfo=timezone.utc))
    cfg = _cfg(tmp_path)
    oznacz_podmiot(conn)
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Licencja", "491", date(2026, 2, 10), Decimal("12000"), Decimal("0.20")
    )
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, srodek_id, "2026-03", kontekst=kontekst_testowy("odpis marzec")
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-12")

    uslugi_kpir.stornuj_odpis_i_eksportuj(
        cfg, conn, srodek_id, "2026-12", kontekst=kontekst_testowy("storno odpisu za grudzień")
    )

    miesiace = [r[0] for r in conn.execute(
        "SELECT miesiac FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? ORDER BY miesiac", (srodek_id,)
    )]
    assert miesiace == ["2026-03"]
    kol15_grudzien = [
        Decimal(r[0]) for r in conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-12' AND zrodlo_typ = 'odpis_amortyzacyjny'"
        )
    ]
    assert sum(kol15_grudzien, Decimal("0")) == Decimal("0")

    wynik = uslugi_kpir.zbadz_skladnik_i_eksportuj(
        cfg,
        conn,
        srodek_id,
        kontekst=kontekst_testowy("zbycie po storno"),
        data_zbycia=date(2026, 3, 31),
        przyczyna="S",
        dokument="FV 2/2026",
        przychod=Decimal("500"),
    )
    assert wynik.zbycie.wartosc_niezamortyzowana == Decimal("11800")


def test_migracja_0351_zostawia_stare_wiersze_bez_potwierdzenia(tmp_path):
    """0351 dodaje kolumnę bez wartości dla wierszy sprzed niej: środek przyjęty przed migracją zostaje
    z pustym potwierdzeniem placówki (nie zgadujemy, czy podatnik je złożył), a CHECK odrzuca wartość inną niż 1."""
    katalog = tmp_path / "przed0351"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0351_":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0351.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna) "
        "VALUES ('Dom', '110', '2026-07-15', '500000', '0.025')"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT nazwa, kst, stawka_amortyzacji_roczna, potwierdzenie_placowki FROM srodek_trwaly"
    ).fetchall() == [("Dom", "110", "0.025", None)]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE srodek_trwaly SET potwierdzenie_placowki = 2")
    conn.close()


def _stary_srodek_2025(conn: sqlite3.Connection, **nadpisania) -> int:
    """Środek przyjęty 10.03.2025, przed prowadzeniem KPiR w programie: remanent jest tylko za 2026 (fixture),
    więc raty 2025 nie wrócą do księgi. Wartość 12 000 zł, stawka 20 %: rata 200 zł, pierwsza za 2025-04."""
    dane = {
        "nazwa": "Stary sprzęt",
        "kst": "491",
        "data_przyjecia": date(2025, 3, 10),
        "wartosc_poczatkowa": Decimal("12000"),
        "stawka_amortyzacji_roczna": Decimal("0.20"),
    }
    dane.update(nadpisania)
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        dane.pop("nazwa"),
        dane.pop("kst"),
        dane.pop("data_przyjecia"),
        dane.pop("wartosc_poczatkowa"),
        dane.pop("stawka_amortyzacji_roczna"),
        **dane,
    )


def test_zbycie_starego_srodka_z_odpisami_przed_programem_przechodzi(conn: sqlite3.Connection):
    # Ręcznie: 12 000 zł x 20 % / 12 = 200 zł miesięcznie, rata od 2025-04. Przed programem 9 rat 2025-04..12 = 1 800 zł.
    # W programie zaksięgowano 2026-01..03 = 3 x 200 = 600 zł. Wartość niezamortyzowana: 12 000 - 1 800 - 600 = 9 600 zł.
    srodek_id = _stary_srodek_2025(
        conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12"
    )
    for miesiac in ("2026-01", "2026-02", "2026-03"):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, miesiac)

    wiersz = srodki_trwale.wszystkie_srodki_trwale(conn)[0]
    assert wiersz.dotychczasowe_odpisy == Decimal("2400")
    assert wiersz.wartosc_netto == Decimal("9600")

    wynik = srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 3, 15),
        przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/3/2026", przychod=Decimal("5000"),
    )

    assert wynik.wartosc_niezamortyzowana == Decimal("9600")
    assert wynik.luki == ()
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] == "2026-03-15"


def test_plan_po_odpisach_przed_programem_sumuje_sie_do_reszty(conn: sqlite3.Connection):
    # Ręcznie: 12 000 - 1 800 = 10 200 zł. Rozkład 60 rat po 200 zł (2025-04..2030-03) po odrzuceniu 9 rat z 2025
    # daje 51 rat po 200 zł = 10 200 zł, więc nie ma czego obcinać ani dopisywać.
    srodek_id = _stary_srodek_2025(
        conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12"
    )

    plan = srodki_trwale.plan_odpisow(conn, srodek_id)

    assert all(p.miesiac > "2025-12" for p in plan)
    assert plan[0].miesiac == "2026-01"
    assert plan[-1].miesiac == "2030-03"
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("10200")


def test_plan_dopisuje_raty_gdy_odpisy_przed_programem_sa_mniejsze(conn: sqlite3.Connection):
    # Ręcznie: 12 000 - 1 000 = 11 000 zł. Po odrzuceniu 2025 zostaje 51 rat po 200 zł = 10 200 zł, brakuje 800 zł,
    # czyli 4 raty po 200 zł: 2030-04..2030-07. Suma po 2025-12 = 11 000 zł.
    srodek_id = _stary_srodek_2025(
        conn, odpisy_przed_programem=Decimal("1000"), odpisy_przed_programem_do="2025-12"
    )

    plan = srodki_trwale.plan_odpisow(conn, srodek_id)

    assert plan[-1].miesiac == "2030-07"
    assert len(plan) == 55
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("11000")


def test_plan_obcina_nadwyzke_z_konca(conn: sqlite3.Connection):
    # Ręcznie: 12 000 - 2 000 = 10 000 zł. Po odrzuceniu 2025 zostaje 10 200 zł, nadwyżka 200 zł obcięta z końca:
    # ostatnia rata 2030-03 znika, a 2030-02 zostaje. Suma 10 000 zł.
    srodek_id = _stary_srodek_2025(
        conn, odpisy_przed_programem=Decimal("2000"), odpisy_przed_programem_do="2025-12"
    )

    plan = srodki_trwale.plan_odpisow(conn, srodek_id)

    assert plan[-1].miesiac == "2030-02"
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("10000")


def test_zbycie_z_luka_w_zamknietym_miesiacu_pokazuje_miesiac_i_kwote(conn: sqlite3.Connection):
    # Ręcznie: 12 000 zł x 20 % / 12 = 200 zł. Przyjęty 15.07.2026, pierwsza rata 2026-08. Sierpień zaksięgowany, wrzesień
    # zamknięty bez raty (luka, nie wraca do księgi), październik zaksięgowany. Niezamortyzowana: 12 000 - 200 - 200 = 11 600 zł.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2026, 7, 15), Decimal("12000"), Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-09')")
    conn.commit()
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-10")

    wynik = srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 10, 20),
        przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/10/2026", przychod=Decimal("5000"),
    )

    assert wynik.luki == (("2026-09", Decimal("200.00")),)
    assert wynik.wartosc_niezamortyzowana == Decimal("11600")
    opis = srodki_trwale.opis_zapisu_zbycia(wynik)
    assert "2026-09" in opis
    assert "200,00" in opis


def test_zbycie_starego_srodka_bez_odpisow_przed_programem_odmawia(conn: sqlite3.Connection):
    # Raty 2025-04..12 nie mają remanentu i nie ma pola odpisów przed programem: nie da się ich zaksięgować, więc
    # zbycie nie może zawyżyć wartości niezamortyzowanej. Odmowa przed zapisem, a zbycie nie zostaje w ewidencji.
    srodek_id = _stary_srodek_2025(conn)

    with pytest.raises(KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn, srodek_id, data_zbycia=date(2026, 3, 15),
            przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/3/2026", przychod=Decimal("5000"),
        )

    assert blad.value.kod == "kpir.zbycie_brak_odpisow_przed_programem"
    assert "odpisy-przed" in str(blad.value)
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None


@pytest.mark.parametrize(
    ("odpisy", "do"),
    [(Decimal("1800"), None), (None, "2025-12")],
)
def test_odpisy_przed_programem_bez_drugiej_daty_odmawia_przed_zapisem(conn: sqlite3.Connection, odpisy, do):
    # Oba pola są wymagane razem: kwota bez miesiąca nie mówi, które raty objęła, a miesiąc bez kwoty nic nie mówi.
    with pytest.raises(KpirError) as blad:
        _stary_srodek_2025(conn, odpisy_przed_programem=odpisy, odpisy_przed_programem_do=do)

    assert blad.value.kod == "kpir.odpisy_przed_niepelne"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


@pytest.mark.parametrize("odpisy", [Decimal("12001"), Decimal("-1")])
def test_odpisy_przed_programem_poza_zakresem_odmawia_przed_zapisem(conn: sqlite3.Connection, odpisy):
    # Kwota od 0 do wartości początkowej (przy przyjęciu nic nie jest jeszcze zaksięgowane).
    with pytest.raises(KpirError) as blad:
        _stary_srodek_2025(conn, odpisy_przed_programem=odpisy, odpisy_przed_programem_do="2025-12")

    assert blad.value.kod == "kpir.odpisy_przed_zakres"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0
