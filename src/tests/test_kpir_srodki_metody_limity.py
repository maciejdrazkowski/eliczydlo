"""Testy metod amortyzacji i limitów samochodu (art. 22i, 22j, 22k, 23 ust. 1 pkt 4,
46, 46a, 47, 47a ustawy o PIT): Wykaz stawek przez KŚT, odmowa przy samochodzie bez
kategorii, plan degresywny i jednorazowy, koszt samochodu po limicie."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.kpir import kst as kst_slownik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.podatki import rejestr_regul


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


DZIEN = date(2026, 7, 1)


# --- Wykaz stawek przez KŚT ---


def test_wykaz_ma_wiersze_z_podstawa_i_bez_zdublowanych_pozycji():
    wiersze = rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH
    assert len(wiersze) == 143
    assert len({(w.pozycja, w.symbol_kst, w.stawka) for w in wiersze}) == len(wiersze)
    assert all(w.symbol_kst.isdigit() for w in wiersze)
    assert all(w.podstawa.jednostka.startswith("zał. 1 poz. ") for w in wiersze)


def test_komputer_kst_491_dostaje_30_procent_po_przekodowaniu():
    # 491 to rodzaj KŚT 2010; po przekodowaniu (DU/2016/1864, pkt 2.17) to 487
    # „Zespoły komputerowe”, pozycja 30 % w Wykazie.
    assert kst_slownik.stawka_z_wykazu("491", DZIEN) == Decimal("0.30")
    assert kst_slownik.stawka_z_wykazu("487", DZIEN) == Decimal("0.30")


def test_samochod_osobowy_741_ma_20_procent_i_jest_rozpoznawany():
    assert kst_slownik.stawka_z_wykazu("741", DZIEN) == Decimal("0.20")
    assert kst_slownik.jest_samochod_osobowy("741")
    assert not kst_slownik.jest_samochod_osobowy("491")


def test_najdluzszy_symbol_wygrywa_z_grupa():
    # 103 (kioski, 10 %) ma pierwszeństwo przed grupą 10 (budynki, 2,5 %).
    assert kst_slownik.stawka_z_wykazu("103", DZIEN) == Decimal("0.10")
    assert kst_slownik.stawka_z_wykazu("110", DZIEN) == Decimal("0.025")


def test_symbol_z_dwiema_stawkami_jest_odmowa():
    # 745: trolejbusy i ciężarówki elektryczne 14 %, pozostałe elektryczne 18 %.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("745", DZIEN)
    assert blad.value.kod == "kpir.kst_niejednoznaczny"


def test_symbol_bez_stawki_w_wykazie_jest_odmowa():
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("999", DZIEN)
    assert blad.value.kod == "kpir.kst_bez_stawki"


def test_przyjecie_bez_stawki_bierze_stawke_z_wykazu(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Komputer", "491", date(2026, 7, 15), Decimal("5000")
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT stawka_amortyzacji_roczna FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()
    assert Decimal(wiersz["stawka_amortyzacji_roczna"]) == Decimal("0.30")


# --- samochód osobowy: art. 23 ust. 1 pkt 4 (K2.22, K2.24) ---


def test_samochod_200_000_bez_kategorii_nie_dostaje_odpisu(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", date(2026, 7, 15), Decimal("200000"), Decimal("0.20")
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.samochod_bez_kategorii"


def test_samochod_kategoria_c_ksiegowany_z_limitem(conn: sqlite3.Connection):
    # Ręcznie: odpis miesięczny 200 000 × 20 % / 12 = 3 333,33 zł. Limit lit. c 100 000 zł:
    # udział 100 000 / 200 000 = 0,5; koszt w KPiR 3 333,33 × 0,5 = 1 666,665 → 1 666,67 zł.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Samochód",
        "741",
        date(2026, 7, 15),
        Decimal("200000"),
        Decimal("0.20"),
        kategoria_samochodu="c",
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("1666.67")
    assert "limit art. 23 ust. 1 pkt 4" in wpis["kol8_opis"]
    odpis = conn.execute(
        "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()
    assert Decimal(odpis["kwota"]) == Decimal("3333.33")


def test_samochod_kategoria_tylko_dla_samochodu(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Laptop",
            "491",
            date(2026, 7, 15),
            Decimal("12000"),
            Decimal("0.20"),
            kategoria_samochodu="a",
        )


def test_koszt_samochodu_udzial_limitu():
    wartosc = Decimal("200000")
    assert srodki_trwale.udzial_limitu_samochodu(wartosc, rejestr_regul.SAMOCHOD_LIMIT_KAT_C, DZIEN) == Decimal("0.5")
    # Wartość równa limitowi: udział 1.
    assert (
        srodki_trwale.udzial_limitu_samochodu(
            Decimal("100000"), rejestr_regul.SAMOCHOD_LIMIT_KAT_C, DZIEN
        )
        == Decimal("1")
    )
    # Lit. a (225 000 zł) dla samochodu 300 000 zł: 225 000 / 300 000 = 0,75.
    assert srodki_trwale.udzial_limitu_samochodu(
        Decimal("300000"), rejestr_regul.SAMOCHOD_LIMIT_KAT_A, DZIEN
    ) == Decimal("0.75")


def test_paliwo_mieszany_75_procent():
    # 1 000 zł paliwa przy użytku mieszanym: 25 % wyłączone (pkt 46a), koszt 750,00 zł.
    assert srodki_trwale.koszt_uzywania_samochodu_mieszany(Decimal("1000"), DZIEN) == Decimal("750.00")


def test_samochod_poza_majatkiem_20_procent():
    # Pkt 46: koszty używania samochodu niebędącego składnikiem majątku w 20 %.
    assert srodki_trwale.koszt_samochodu_poza_majatkiem(Decimal("1000"), DZIEN) == Decimal("200.00")


def test_ubezpieczenie_samochodu_limit_150_000():
    # Pkt 47: składka 3 000 zł od samochodu 200 000 zł: udział 150 000 / 200 000 = 0,75.
    koszt = srodki_trwale.koszt_samochodu(
        Decimal("3000"), Decimal("200000"), rejestr_regul.SAMOCHOD_LIMIT_UBEZPIECZENIE, DZIEN
    )
    assert koszt == Decimal("2250.00")


def test_samochod_nie_moze_byc_degresywny(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Samochód",
            "741",
            date(2026, 7, 15),
            Decimal("90000"),
            metoda="degresywna",
        )
    assert blad.value.kod == "kpir.metoda_niedozwolona"


# --- metoda degresywna (K2.23) ---


def test_degresywna_pierwszy_rok_dwa_razy_stawka(conn: sqlite3.Connection):
    # Ręcznie: 100 000 zł × 14 % × 2,0 = 28 000 zł w pierwszym roku. Przyjęcie w grudniu
    # 2026, pierwszy odpis za styczeń 2027, pełny rok 2027 daje 28 000,00 zł.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2026, 12, 15),
        Decimal("100000"),
        Decimal("0.14"),
        metoda="degresywna",
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    rok_2027 = [p for p in plan if p.miesiac.startswith("2027-")]
    assert len(rok_2027) == 12
    assert sum((p.kwota for p in rok_2027), Decimal("0")) == Decimal("28000.00")
    assert rok_2027[0].kwota == Decimal("2333.33")
    assert rok_2027[-1].kwota == Decimal("2333.37")


def test_degresywna_plan_sumuje_sie_do_wartosci_poczatkowej(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2026, 12, 15),
        Decimal("100000"),
        Decimal("0.14"),
        metoda="degresywna",
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("100000.00")
    # Po pierwszym roku odpisy są liniowe od wartości początkowej: 14 000 zł rocznie.
    rok_2028 = [p for p in plan if p.miesiac.startswith("2028-")]
    assert sum((p.kwota for p in rok_2028), Decimal("0")) == Decimal("14000.00")


def test_degresywna_nie_dla_grupy_1(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Budynek",
            "10",
            date(2026, 7, 15),
            Decimal("90000"),
            Decimal("0.025"),
            metoda="degresywna",
        )
    assert blad.value.kod == "kpir.metoda_niedozwolona"


# --- metoda jednorazowa (K2.23): bez potwierdzenia uprawnienia odmowa ---


def test_jednorazowa_wymaga_potwierdzenia_uprawnienia(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Maszyna", "491", date(2026, 7, 15), Decimal("9000"), metoda="jednorazowa"
        )
    assert blad.value.kod == "kpir.jednorazowy_bez_uprawnienia"


def test_jednorazowa_caly_odpis_w_miesiacu_przyjecia(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2026, 7, 15),
        Decimal("9000"),
        metoda="jednorazowa",
        uprawnienie_jednorazowe=True,
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert [(p.miesiac, p.kwota) for p in plan] == [("2026-07", Decimal("9000"))]


# --- przy zakupie spoza wykazu i używanym: art. 22j ---


def test_uzywany_stawka_za_wysoka_dla_minimum(conn: sqlite3.Connection):
    # Wartość 20 000 zł, grupa 4: minimum 24 miesiące, więc stawka najwyżej 50 %.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Maszyna używana",
            "491",
            date(2026, 7, 15),
            Decimal("20000"),
            Decimal("0.60"),
            uzywany=True,
        )
    assert blad.value.kod == "kpir.okres_amortyzacji_za_krotki"


def test_uzywany_stawka_dopuszczalna(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna używana",
        "491",
        date(2026, 7, 15),
        Decimal("20000"),
        Decimal("0.50"),
        uzywany=True,
    )
    assert srodek_id > 0


def test_uzywany_budynek_nieobslugiwany(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Budynek", "10", date(2026, 7, 15), Decimal("90000"), Decimal("0.025"), uzywany=True
        )
    assert blad.value.kod == "kpir.uzywany_nieobslugiwany"


def test_metoda_nieznana_jest_bledem_wartosci(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Maszyna", "491", date(2026, 7, 15), Decimal("9000"), Decimal("0.2"), metoda="kosmiczna"
        )


def test_wnip_bez_stawki_jest_odmowa_a_nie_stawka_z_wykazu(conn: sqlite3.Connection):
    # WNiP nie bierze stawki z Wykazu po KŚT: okresy są w art. 22m, których program nie zna.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Licencja", "491", date(2026, 7, 15), Decimal("9000"), rodzaj_skladnika="wnip"
        )
    assert blad.value.kod == "kpir.stawka_wnip_wymagana"
