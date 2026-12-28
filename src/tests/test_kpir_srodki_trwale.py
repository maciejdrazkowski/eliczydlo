"""Testy kpir.srodki_trwale: amortyzacja liniowa, odpis do KPIR kol. 15,
ewidencja osobna od remanentu."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from eliczydlo.core import db, dziennik, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.bledy import KpirError, NieprawidloweDaneError, PodatkiError
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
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


# --- odpisy sprzed programu: dopisywane raty, poprawka wartości, granice miesiąca, wykaz, spółka ---


def test_dopisane_raty_sa_zwykla_rata_a_nie_koncowka_rozkladu(conn: sqlite3.Connection):
    """Ręcznie. Wartość 12 345,67 zł, stawka 20 %: 12 345,67 × 0,20 / 12 = 205,7611… → rata 205,76 zł.
    Rozkład od 2024-02 (przyjęcie 10.01.2024): 60 × 205,76 = 12 345,60 zł, reszta 0,07 zł w 61. racie, 2029-02.
    Odpisy sprzed programu: 4 320,96 zł = 21 × 205,76 zł, do 2025-12. Miesiące 2024-02..2025-12 to 23 raty,
    więc dwie z nich nie są w tej kwocie, a reszta do rozłożenia = 12 345,67 − 4 320,96 = 8 024,71 zł.
    Raty po 2025-12 w rozkładzie: 2026-01..2029-01 = 37 × 205,76 = 7 613,12 zł, plus 0,07 zł w 2029-02:
    razem 7 613,19 zł, brak 8 024,71 − 7 613,19 = 411,52 zł.
    Poprawka: ostatnia rata 2029-02 (0,07 zł) dopełniona do 205,76 zł (+205,69 zł), brak 205,83 zł.
    Potem 2029-03 = 205,76 zł (brak 0,07 zł) i 2029-04 = 0,07 zł. Razem 39 × 205,76 + 0,07 = 8 024,71 zł, 40 rat.
    Przed poprawką dopisywano 0,07 zł przez 5 879 miesięcy."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna", "491", date(2024, 1, 10), Decimal("12345.67"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("4320.96"), odpisy_przed_programem_do="2025-12",
    )

    ogon = [p for p in srodki_trwale.plan_odpisow(conn, srodek_id) if p.miesiac > "2025-12"]

    assert sum((p.kwota for p in ogon), Decimal("0")) == Decimal("8024.71")
    assert len(ogon) == 40
    assert [(p.miesiac, p.kwota) for p in ogon[-3:]] == [
        ("2029-02", Decimal("205.76")),
        ("2029-03", Decimal("205.76")),
        ("2029-04", Decimal("0.07")),
    ]
    assert all(p.kwota == Decimal("205.76") for p in ogon[:-1])


def test_dopisywanie_rat_ma_limit_i_odmawia_przed_zapisem(conn: sqlite3.Connection, monkeypatch):
    """Limit chroni przed planem bez końca (rata z groszy przy dużej reszcie): odmowa przed zapisem, nie obcięcie.
    Dla tych danych dopisują się dwie raty (2029-03 i 2029-04), więc limit 1 musi odmówić już przy drugiej: pętla
    przegląda miesiące po ostatniej racie i przy `przejrzane > limit` rzuca `kpir.odpisy_przed_plan_za_dlugi`."""
    monkeypatch.setattr(srodki_trwale, "_MAKS_RAT_DOPISANYCH", 1)

    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Maszyna", "491", date(2024, 1, 10), Decimal("12345.67"), Decimal("0.20"),
            odpisy_przed_programem=Decimal("4320.96"), odpisy_przed_programem_do="2025-12",
        )

    assert blad.value.kod == "kpir.odpisy_przed_plan_za_dlugi"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_zaksiegowana_rata_po_poprawce_przed_zostaje_i_suma_rat_rowna_reszcie(conn: sqlite3.Connection):
    """Ręcznie. Wartość 12 000 zł, stawka 20 %: rata 200 zł. Przyjęcie 10.03.2025, rozkład 2025-04..2030-03 (60 × 200 zł).
    Odpisy sprzed programu 11 850 zł do 2025-12: reszta 150 zł, więc po 2025-12 zostaje tylko 2026-01 = 150 zł
    (rata przycięta z końca rozkładu). Księgujemy 2026-01 na 150 zł.
    Poprawka: odpisy sprzed programu 6 000 zł, reszta 12 000 − 6 000 = 6 000 zł. Zaksięgowane 150 zł zostaje w 2026-01,
    2026-02..2028-06 po 200 zł (29 × 200 = 5 800 zł), 2028-07 po 50 zł. Razem 150 + 5 800 + 50 = 6 000 zł."""
    srodek_id = _stary_srodek_2025(
        conn, odpisy_przed_programem=Decimal("11850"), odpisy_przed_programem_do="2025-12"
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-01")
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, odpisy_przed_programem=Decimal("6000"))

    ogon = [p for p in srodki_trwale.plan_odpisow(conn, srodek_id) if p.miesiac > "2025-12"]

    assert (ogon[0].miesiac, ogon[0].kwota, ogon[0].zaksiegowany) == ("2026-01", Decimal("150"), True)
    assert (ogon[-1].miesiac, ogon[-1].kwota) == ("2028-07", Decimal("50"))
    assert len(ogon) == 31
    assert all(p.kwota == Decimal("200") for p in ogon[1:-1])
    assert sum((p.kwota for p in ogon), Decimal("0")) == Decimal("6000")


def test_zaksiegowany_odpis_za_miesiac_poza_skroconym_rozkladem_wchodzi_do_planu(conn: sqlite3.Connection):
    """Ręcznie. Wartość 12 000 zł, stawka 20 %, przyjęcie 10.03.2025, odpisy sprzed programu 1 800 zł do 2025-12
    (9 rat 2025-04..12). Reszta do rozłożenia 10 200 zł. Remanent 2030 i księgowanie 2030-01 na 200 zł (plan przed
    zmianą stawki: 2026-01..2030-03 po 200 zł, równo z resztą). Potem stawka za 2028 zmieniona na 40 %: rata 400 zł,
    rok 2028 = 11 × 400 + 400 w grudniu = 4 800 zł. Rozkład po 2025-12: 2026 = 2 400, 2027 = 2 400, 2028 = 4 800,
    2029-01..03 = 3 × 200 = 600 zł, razem 10 200 zł, koniec w 2029-03. Zaksięgowane 2030-01 leży poza rozkładem.
    Suma planu musi wynosić resztę, więc zaksięgowane 200 zł wchodzi do planu, a z końca rozkładu schodzi 200 zł:
    2029-03 znika, 2029-02 = 200 zł. Oczekiwane: suma 10 200 zł, bez 2029-03, ostatnia pozycja 2030-01 = 200 zł zaksięgowana."""
    srodek_id = _stary_srodek_2025(conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2030, data_spisu=date(2030, 1, 1), wartosc=Decimal("0"))
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2030-01")
    conn.execute(
        "INSERT INTO srodek_stawka_roku (srodek_trwaly_id, rok, stawka) VALUES (?, 2028, '0.40')", (srodek_id,)
    )

    ogon = [p for p in srodki_trwale.plan_odpisow(conn, srodek_id) if p.miesiac > "2025-12"]

    assert sum((p.kwota for p in ogon), Decimal("0")) == Decimal("10200")
    assert "2029-03" not in [p.miesiac for p in ogon]
    assert (ogon[-2].miesiac, ogon[-2].kwota) == ("2029-02", Decimal("200"))
    assert (ogon[-1].miesiac, ogon[-1].kwota, ogon[-1].zaksiegowany) == ("2030-01", Decimal("200"), True)


def test_dopelnienie_i_dopisanie_rat_licza_sie_ze_stawki_roku(conn: sqlite3.Connection, monkeypatch):
    """Ręcznie. Wartość 12 000 zł, stawka bazowa 25 %: rata 250 zł. Przyjęcie 10.02.2026, pierwsza rata 2026-03.
    Stawka za 2030 zmieniona na 10 %: rata 12 000 × 0,10 / 12 = 100 zł.
    Rozkład: 2026-03..2029-12 = 46 × 250 zł = 11 500 zł, 2030-01..05 = 5 × 100 zł = 500 zł, razem 12 000 zł.
    Odpisy sprzed programu 700 zł do 2026-06, więc reszta do rozłożenia 12 000 − 700 = 11 300 zł.
    Po 2026-06 w rozkładzie: 2026-07..2029-12 = 42 × 250 zł = 10 500 zł i 2030-01..05 = 500 zł, razem 11 000 zł.
    Brak 11 300 − 11 000 = 300 zł. Ostatnia rata rozkładu, 2030-05, ma już stawkę 2030 (100 zł), więc się nie dopełnia.
    Dopisanie od 2030-06 po stawce 2030: 06, 07 i 08 po 100 zł, brak zero.
    Oczekiwane: suma po 2026-06 równa 11 300 zł, raty 2026-07..2029-12 po 250 zł, 2030-05..08 po 100 zł."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 12, 15, tzinfo=timezone.utc))
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna", "491", date(2026, 2, 10), Decimal("12000"), Decimal("0.25"),
        odpisy_przed_programem=Decimal("700"), odpisy_przed_programem_do="2026-06",
    )
    conn.execute(
        "INSERT INTO srodek_stawka_roku (srodek_trwaly_id, rok, stawka) VALUES (?, 2030, '0.10')", (srodek_id,)
    )

    ogon = [(p.miesiac, p.kwota) for p in srodki_trwale.plan_odpisow(conn, srodek_id) if p.miesiac > "2026-06"]

    assert sum((k for _, k in ogon), Decimal("0")) == Decimal("11300")
    assert all(k == Decimal("250") for m, k in ogon if m < "2030-01")
    assert ogon[-4:] == [
        ("2030-05", Decimal("100")),
        ("2030-06", Decimal("100")),
        ("2030-07", Decimal("100")),
        ("2030-08", Decimal("100")),
    ]


def test_odpisy_przed_programem_przy_degresywnej_zachowuja_sume_reszty(conn: sqlite3.Connection, monkeypatch):
    """Metoda degresywna z odpisami sprzed programu, w zakresie, który program umie policzyć: przyjęcie 10.02.2026,
    współczynnik 2,0 obowiązuje od 1.01.2026 (rejestr). Ręcznie: 12 345,67 zł, stawka 30 %, odpisy sprzed programu
    1 000,00 zł do 2026-06, więc do rozłożenia po 2026-06 zostaje 12 345,67 − 1 000,00 = 11 345,67 zł.
    Niezmiennik: suma rat po 2026-06 równa się tej reszcie co do grosza, każda rata jest dodatnia."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 12, 15, tzinfo=timezone.utc))
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna", "491", date(2026, 2, 10), Decimal("12345.67"), Decimal("0.30"),
        metoda="degresywna", odpisy_przed_programem=Decimal("1000.00"), odpisy_przed_programem_do="2026-06",
    )

    ogon = [p for p in srodki_trwale.plan_odpisow(conn, srodek_id) if p.miesiac > "2026-06"]

    assert sum((p.kwota for p in ogon), Decimal("0")) == Decimal("11345.67")
    assert all(p.kwota > 0 for p in ogon)


def test_degresywna_przed_programem_przed_2026_odmawia_bez_zapisu(conn: sqlite3.Connection):
    """Współczynnik degresywny (art. 22k ust. 1 PIT) jest w rejestrze od 1.01.2026, więc za 2024 program nie zgaduje
    współczynnika: odmawia kodem `kpir.degresywna_brak_wspolczynnika` ze zdaniem dla człowieka, zanim cokolwiek zapisze.
    Odmowa idzie przed INSERT-em, więc żaden środek nie zostaje w bazie."""
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Maszyna", "491", date(2024, 1, 10), Decimal("12345.67"), Decimal("0.30"),
            metoda="degresywna", odpisy_przed_programem=Decimal("1000.00"), odpisy_przed_programem_do="2025-12",
        )

    assert blad.value.kod == "kpir.degresywna_brak_wspolczynnika"
    assert "2026-01-01" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_odpis_za_miesiac_z_luka_po_zbyciu_odmawia(conn: sqlite3.Connection):
    """Ręcznie: 12 000 zł × 20 % / 12 = 200 zł. Odpisy 2026-08 i 2026-10 zaksięgowane (400 zł), 2026-09 zamknięty
    bez raty (luka 200 zł). Zbycie 20.10.2026: wartość niezamortyzowana = 12 000 − 400 = 11 600 zł, czyli ta luka
    już jest w koszcie zbycia. Odpis za 2026-09 musi odmówić, bo drugi raz zawyżyłby koszty: 400 + 11 600 = 12 000 zł,
    nie 12 200 zł."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop roboczy", "491", date(2026, 7, 15), Decimal("12000"), Decimal("0.20"),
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

    # Miesiąc 2026-09 jest znów otwarty (otwarcie z powodem), ale rata już nie wróci do księgi.
    kpir_zamkniecie.otworz_miesiac(conn, "2026-09", "spóźniona faktura")
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")

    assert blad.value.kod == "kpir.odpis_po_zbyciu_w_koszcie"
    suma_ksiegi = sum(
        (Decimal(w[0]) for w in conn.execute("SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,))),
        Decimal("0"),
    )
    assert suma_ksiegi + wynik.wartosc_niezamortyzowana == Decimal("12000")


def test_poprawka_kwoty_odpisow_przed_programem_przed_zbyciem_zapisuje_slad(conn: sqlite3.Connection):
    srodek_id = _stary_srodek_2025(conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12")

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, odpisy_przed_programem=Decimal("1900"))

    zapisana = conn.execute("SELECT odpisy_przed_programem FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0]
    assert Decimal(zapisana) == Decimal("1900")
    zmiany = [
        w for w in dziennik.wpisy_encji(conn, encja="srodek_trwaly", encja_id=srodek_id)
        if w["operacja"] == "uzupelnienie_danych_jpk_st"
    ]
    assert len(zmiany) == 1
    assert "1800" in zmiany[0]["dane_przed"]


def test_poprawka_miesiaca_do_przed_zbyciem_przenosi_raty(conn: sqlite3.Connection, monkeypatch):
    # Literówka 2026-12 zamiast 2025-12 wycina z planu cały 2026 rok. Bez zaksięgowanych odpisów poprawka przechodzi.
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 1, 15, tzinfo=timezone.utc))
    srodek_id = _stary_srodek_2025(conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2026-12")
    assert "2026-01" not in [p.miesiac for p in srodki_trwale.plan_odpisow(conn, srodek_id)]

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, odpisy_przed_programem_do="2025-12")

    assert "2026-01" in [p.miesiac for p in srodki_trwale.plan_odpisow(conn, srodek_id)]


@pytest.mark.parametrize(
    ("do", "kod"),
    [("2027-01", "kpir.odpisy_przed_do_w_przyszlosci"), ("2025-02", "kpir.odpisy_przed_do_przed_przyjeciem")],
)
def test_odpisy_przed_programem_granice_miesiaca_do_odmawiaja_przed_zapisem(
    conn: sqlite3.Connection, monkeypatch, do, kod
):
    # Dziś 15.01.2027: `do` musi być przed bieżącym miesiącem i nie przed miesiącem przyjęcia (10.03.2025).
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2027, 1, 15, tzinfo=timezone.utc))

    with pytest.raises(KpirError) as blad:
        _stary_srodek_2025(conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do=do)

    assert blad.value.kod == kod
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_odpisy_przed_programem_z_ulamkiem_grosza_odmawiaja(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        _stary_srodek_2025(conn, odpisy_przed_programem=Decimal("1800.001"), odpisy_przed_programem_do="2025-12")

    assert blad.value.kod == "kpir.odpisy_przed_grosze"


@pytest.mark.parametrize("nieskonczona", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_odpisy_przed_programem_nieskonczone_odmawiaja_przed_zapisem(conn: sqlite3.Connection, nieskonczona):
    """NaN i nieskończoność nie mają wykładnika liczbowego: `as_tuple().exponent` zwraca wtedy literę ('n', 'N', 'F'),
    a porównanie z liczbą rzuca `TypeError` zamiast odmowy. Ręcznie: kwota 'NaN' albo 'Infinity' nie jest kwotą do grosza,
    więc program odmawia kodem `kpir.odpisy_przed_nieskonczone` przed zapisem, bez wpisu w tabeli środków.
    Bez poprawki kod pada na `TypeError` (asercja kodu się nie wykonuje)."""
    with pytest.raises(KpirError) as blad:
        _stary_srodek_2025(conn, odpisy_przed_programem=nieskonczona, odpisy_przed_programem_do="2025-12")

    assert blad.value.kod == "kpir.odpisy_przed_nieskonczone"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_wykaz_dolicza_odpisy_sprzed_programu_do_kosztow(conn: sqlite3.Connection):
    """Ręcznie: odpisy sprzed programu 1 800 zł do 2025-12 (9 rat × 200 zł, 2025-04..12). Odpisy sprzed programu
    były kosztem w latach przed programem, więc w wykazie na 30.06.2026 wchodzą do sumy odpisów i do kwoty
    zaliczonej do kosztów: 1 800,00 zł w obu polach."""
    srodek_id = _stary_srodek_2025(conn, odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12")
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("12000"))

    (wiersz,) = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))

    assert wiersz.suma_odpisow == Decimal("1800")
    assert wiersz.zaliczone_do_kosztow == Decimal("1800")


def test_wykaz_odmawia_samochodu_powyzej_limitu_z_odpisami_sprzed_programu(conn: sqlite3.Connection):
    """Samochód osobowy kategorii a ma limit kosztu odpisu 225 000 zł (art. 23 ust. 1 pkt 4 lit. a). Wartość 300 000 zł
    przekracza limit, więc kwota odpisów sprzed programu zaliczona do kosztów zależy od limitów z lat, których program
    nie zna. Wykaz odmawia przed podaniem kwoty."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód służbowy", "741", date(2025, 3, 10), Decimal("300000"), Decimal("0.20"),
        kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("300000"))

    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))

    assert blad.value.kod == "kpir.wykaz_samochod_przed_programem"
    assert "Samochód służbowy" in str(blad.value)
    assert "kwoty odpisów zaliczonej do kosztów" in str(blad.value)


def test_wykaz_odmawia_745_osobowego_powyzej_limitu_z_odpisami_sprzed_programu(conn: sqlite3.Connection):
    """KST 745 z kategorią a jest samochodem osobowym (art. 23 ust. 1 pkt 4), tak jak 741. Ręcznie: wartość 300 000 zł
    przekracza limit kategorii a 225 000 zł, więc kwota odpisów sprzed programu zaliczona do kosztów zależy od limitów
    z lat bez programu. Wykaz odmawia przed podaniem kwoty."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Osobowy elektryczny", "745", date(2025, 3, 10), Decimal("300000"), Decimal("0.20"),
        kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("300000"))

    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))

    assert blad.value.kod == "kpir.wykaz_samochod_przed_programem"
    assert "Osobowy elektryczny" in str(blad.value)


def test_wykaz_podaje_odpisy_sprzed_programu_taniego_samochodu(conn: sqlite3.Connection):
    """Samochód kategorii a za 12 000 zł jest poniżej limitu 225 000 zł: cały koszt odpisów sprzed programu (9 × 200 zł =
    1 800 zł) jest znany, więc wykaz go podaje i nie odmawia całego wykazu firmy."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód służbowy", "741", date(2025, 3, 10), Decimal("12000"), Decimal("0.20"),
        kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("12000"))

    (wiersz,) = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))

    assert wiersz.zaliczone_do_kosztow == Decimal("1800")


def test_spolka_nie_przyjmuje_odpisow_sprzed_programu_w_uslugach(tmp_path):
    """Spółka z o.o. liczy amortyzację do CIT, a nie z KPiR, więc pola odpisów sprzed programu odmawia usługa
    przyjęcia i uzupełnienia, zanim zapisze cokolwiek. Ten sam predykat co przy kategorii samochodu."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY_SPOLKA

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Spółka testowa",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    spolka_conn = db.polacz(wynik.sciezka_bazy)
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
                cfg, spolka_conn, kontekst=kontekst_testowy("przyjęcie", nip=NIP_TESTOWY_SPOLKA),
                nazwa="Maszyna", kst="491", data_przyjecia=date(2025, 3, 10),
                wartosc_poczatkowa=Decimal("12000"), stawka_amortyzacji_roczna=Decimal("0.20"),
                odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
            )
        assert blad.value.kod == "kpir.odpisy_przed_nie_dla_spolki"
        assert spolka_conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0

        srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
            spolka_conn, "Maszyna", "491", date(2025, 3, 10), Decimal("12000"), Decimal("0.20"),
        )
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_kpir.uzupelnij_dane_jpk_st_i_eksportuj(
                cfg, spolka_conn, kontekst=kontekst_testowy("uzupełnienie", nip=NIP_TESTOWY_SPOLKA),
                srodek_trwaly_id=srodek_id, rok_eksportu=2026,
                odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
            )
        assert blad.value.kod == "kpir.odpisy_przed_nie_dla_spolki"
    finally:
        spolka_conn.close()


def test_rada_o_odpisach_w_pelnej_kwocie_rozroznia_otwarty_zamkniety_i_zbyty(conn: sqlite3.Connection):
    """Ręcznie: 12 000 zł × 20 % / 12 = 200 zł. Odpis za 2026-08 zaksięgowany w pełnej kwocie.
    Miesiąc otwarty: rada mówi o stornie, nie o otwarciu. Ten sam miesiąc zamknięty: rada każe najpierw otworzyć
    miesiąc z powodem, potem stornować. Po zbyciu 20.10.2026 storna już nie ma, więc rada mówi to wprost.
    Każdy z trzech tekstów ma inne słowo kluczowe, więc asercje rozróżniają gałęzie."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2026, 7, 15), Decimal("12000"), Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")

    otwarty = uslugi_kpir.rada_o_odpisach_w_pelnej_kwocie(conn, srodek_id, ("2026-08",))
    assert "odpis-storno" in otwarty
    assert "otworz-miesiac" not in otwarty

    conn.execute("INSERT INTO zamkniecie_miesiaca (okres) VALUES ('2026-08')")
    conn.commit()
    zamkniety = uslugi_kpir.rada_o_odpisach_w_pelnej_kwocie(conn, srodek_id, ("2026-08",))
    assert "otworz-miesiac" in zamkniety
    assert zamkniety.index("otworz-miesiac") < zamkniety.index("odpis-storno")

    conn.execute("UPDATE srodek_trwaly SET data_zbycia = '2026-10-20', przyczyna_zbycia = 'S' WHERE id = ?", (srodek_id,))
    zbyty = uslugi_kpir.rada_o_odpisach_w_pelnej_kwocie(conn, srodek_id, ("2026-08",))
    assert "zbyty" in zbyty
    assert "nie przejdzie" in zbyty
    assert "odpis-storno" not in zbyty


def test_zbycie_odmawia_gdy_odpisy_sprzed_programu_siegaja_za_miesiac_zbycia(conn: sqlite3.Connection):
    """Wartość 12 000 zł, rata 200 zł (20 %), przyjęty 10.01.2024. Odpisy sprzed programu obejmują miesiące do 2026-11
    włącznie, a zbycie jest 2026-06-20. Miesiące 2026-07..2026-11 są PO zbyciu: odpisy sprzed programu za nie odejmowałyby
    się od wartości niezamortyzowanej składnika, którego firma już nie ma, i zaniżyłyby koszt zbycia. Zbycie musi odmówić
    przed zapisem i wskazać kartotekę do poprawy (`do` = miesiąc zbycia najwyżej)."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2024, 1, 10), Decimal("12000"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("6000"), odpisy_przed_programem_do="2026-11",
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zbadz_skladnik(
            conn, srodek_id, data_zbycia=date(2026, 6, 20),
            przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/6/2026", przychod=Decimal("5000"),
        )
    assert blad.value.kod == "kpir.zbycie_odpisy_przed_za_miesiac_zbycia"
    assert "2026-11" in str(blad.value)
    assert conn.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None


def test_zbycie_przyjmuje_odpisy_sprzed_programu_konczace_sie_w_miesiacu_zbycia(conn: sqlite3.Connection):
    """Granica: `do` = miesiąc zbycia włącznie jest dopuszczalne. Ręcznie: 12 000 zł, 20 %, przyjęty 10.01.2024,
    odpisy sprzed programu 4 800 zł do 2025-12 (24 × 200 zł), zbycie 2026-06-20. Wartość niezamortyzowana:
    12 000 − 4 800 − 6 × 200 (2026-01..06) = 6 000 zł. Odmowa dla `do` późniejszego niż zbycie nie łapie tu niczego."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "491", date(2024, 1, 10), Decimal("12000"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("4800"), odpisy_przed_programem_do="2025-12",
    )
    for miesiac in ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"):
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, miesiac)
    wynik = srodki_trwale.zbadz_skladnik(
        conn, srodek_id, data_zbycia=date(2026, 6, 20),
        przyczyna=srodki_trwale.PRZYCZYNA_ODPLATNE_ZBYCIE, dokument="FV/6/2026", przychod=Decimal("5000"),
    )
    assert wynik.wartosc_niezamortyzowana == Decimal("6000.00")


def test_wykaz_dla_samochodu_elektrycznego_z_kategoria_odmawia_powyzej_limitu(conn: sqlite3.Connection):
    """KŚT 745 z kategorią. Ręcznie: samochód elektryczny kat. a, limit 225 000 zł (art. 23 ust. 1 pkt 4 lit. a).
    Wartość 300 000 zł > 225 000 zł, więc koszt odpisu jest ograniczony i program nie zna kwoty zaliczonej do kosztów
    z lat sprzed programu: wykaz odmawia. W starym kodzie `jest_samochod_osobowy(kst, None)` nie widzi kategorii,
    więc wykaz dolicza pełne odpisy i nie odmawia (asercja pada)."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Elektryczny", "745", date(2025, 3, 10), Decimal("300000"), Decimal("0.20"),
        kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("300000"))
    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))
    assert blad.value.kod == "kpir.wykaz_samochod_przed_programem"


def test_wykaz_dla_taniego_samochodu_741_nie_odmawia_gdy_koszt_mieści_sie_w_limicie(conn: sqlite3.Connection):
    """KŚT 741 poniżej limitu. Ręcznie: samochód osobowy 12 000 zł, kategoria a (limit 225 000 zł).
    Odpisy sprzed programu 1 800 zł (9 × 200 zł do 2025-12) mieszczą się w limicie, więc koszt jest pełny i znany:
    zaliczone do kosztów 1 800 zł, nie ma powodu do odmowy. Stara odpowiedź (odmowa dla każdego 741 z odpisami)
    zablokowałaby wykaz całej firmy."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Tani samochód", "741", date(2025, 3, 10), Decimal("12000"), Decimal("0.20"),
        kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("12000"))
    (wiersz,) = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))
    assert wiersz.zaliczone_do_kosztow == Decimal("1800")


def test_wykaz_bez_kategorii_samochodu_przyjety_w_2025_liczy_limit_lit_c_przed_2026(conn: sqlite3.Connection):
    """Samochód osobowy bez kategorii, wprowadzony 10.03.2025. Klucz idzie za datą wprowadzenia: lit. c przed 2026 ma
    150 000 zł (art. 30 ustawy z 2.12.2021), a wartość czytamy na dzień wykazu, 30.06.2026. Ręcznie: 120 000 zł
    mieści się w 150 000 zł, więc wykaz nie odmawia (1 800 zł odpisów zaliczone do kosztów). 160 000 zł przekracza
    150 000 zł, więc wykaz odmawia."""
    tani = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Tani", "741", date(2025, 3, 10), Decimal("120000"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, tani, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("120000"))
    (wiersz,) = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))
    assert wiersz.zaliczone_do_kosztow == Decimal("1800")

    drogi = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Drogi", "741", date(2025, 3, 10), Decimal("160000"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, drogi, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("160000"))
    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))
    assert blad.value.kod == "kpir.wykaz_samochod_przed_programem"
    assert "Drogi" in str(blad.value)


def test_wykaz_podaje_zaliczone_do_kosztow_dla_samochodu_powyzej_limitu(conn: sqlite3.Connection):
    """Samochód osobowy kategorii a za 300 000 zł przekracza limit 225 000 zł, więc bez kwoty wykaz odmawia. Z podaną
    kwotą zaliczoną do kosztów wykaz ją podaje. Ręcznie: odpisy sprzed programu 1 800 zł (9 × 200 zł do 2025-12),
    zaliczone do kosztów 1 000 zł. Wykaz: suma odpisów 1 800 zł (wszystkie odpisy), koszt 1 000 zł (tylko zaliczona część)."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód służbowy", "741", date(2025, 3, 10), Decimal("300000"), Decimal("0.20"),
        kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
        odpisy_przed_programem_zaliczone=Decimal("1000"),
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("300000"))

    (wiersz,) = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))

    assert wiersz.zaliczone_do_kosztow == Decimal("1000.00")
    assert wiersz.suma_odpisow == Decimal("1800.00")


def test_zaliczone_wieksze_niz_odpisy_sprzed_programu_odmawia_przed_zapisem(conn: sqlite3.Connection):
    """Zaliczone do kosztów nie mogą przekraczać odpisów sprzed programu. Ręcznie: odpisy 1 800 zł, zaliczone 1 900 zł,
    1 900 > 1 800, więc odmowa `kpir.odpisy_zaliczone_poza_zakresem` i nic nie zapisane."""
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Samochód", "741", date(2025, 3, 10), Decimal("300000"), Decimal("0.20"),
            kategoria_samochodu="a", odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2025-12",
            odpisy_przed_programem_zaliczone=Decimal("1900"),
        )
    assert blad.value.kod == "kpir.odpisy_zaliczone_poza_zakresem"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_wykaz_odmawia_gdy_odpisy_przed_programem_kończą_się_po_dniu_wykazu(conn: sqlite3.Connection):
    """Uwaga 4 z recenzji 360: odpisy sprzed programu do 2026-09 przy wykazie na 30.06.2026 dawały po cichu 0 w sumie.
    Ręcznie: odpisy 1 800 zł (9 × 200 zł) do 2026-09, wykaz na 30.06.2026 nie ma ich w sumie ani w koszcie, więc
    wykaz odmawia z nazwą składnika i kodem `kpir.wykaz_odpisy_przed_do_po_dniu`, zamiast podać zaniżoną sumę."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Laptop", "487", date(2025, 3, 10), Decimal("12000"), Decimal("0.20"),
        odpisy_przed_programem=Decimal("1800"), odpisy_przed_programem_do="2026-09",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, data_nabycia=date(2025, 3, 1), wydatki_nabycia=Decimal("12000"))

    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 6, 30))

    assert blad.value.kod == "kpir.wykaz_odpisy_przed_do_po_dniu"
    assert "Laptop" in str(blad.value)
