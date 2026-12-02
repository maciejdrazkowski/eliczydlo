"""Testy — ciągłość remanentów między latami: `remanent(rok,
'poczatkowy') == remanent(rok-1, 'koncowy')` jest tożsamością (ten sam
fizyczny spis magazynu opisany dwa razy), nie zbieżnością. Sprawdzenie
żyje w warstwie domenowej (`kpir.model.sprawdz_ciaglosc_remanentow`) i w
usługach (wpięte w `zapisz_remanent_poczatkowy` / `zapisz_remanent_
koncowy`), więc CLI i każda przyszła GUI dostają je identycznie.

Cztery stany (`CiaglaoscRemanentow.stan`):
    - `pierwszy_rok` — rok bez poprzednika, NIGDY niezgodność
    - `brak_danych` — poprzednik istnieje księgowo, ale wartość po
      którejś stronie jeszcze nie zapisana — program nie zgaduje zera
    - `zgodne` — obie wartości zapisane i równe
    - `niezgodne` — obie zapisane, różne; WYŁĄCZNIE ten stan zostawia
      ślad w dzienniku zdarzeń (`operacja='remanent_niezgodnosc_
      ciaglosci'`) — nigdy nie blokuje zapisu (właściciel może mieć
      prawdziwy powód, np. korektę roku poprzedniego po fakcie)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie_roku


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wpisy_niezgodnosci(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT operacja, encja, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'remanent_niezgodnosc_ciaglosci'"
    ).fetchall()


# ---------------------------------------------------------------------
# kpir.model.sprawdz_ciaglosc_remanentow — funkcja czysta, cztery stany
# ---------------------------------------------------------------------


def test_pierwszy_rok_dzialalnosci_nie_jest_niezgodnoscia(conn):
    """Rok bez poprzednika (rok == pierwszy_rok_dzialalnosci) — nie ma
    czego porównywać, więc NIGDY niezgodność, nawet gdy remanent(rok-1)
    fizycznie nie istnieje w bazie (bo firma wtedy jeszcze nie działała)."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("1000.00")
    )
    wynik = kpir_model.sprawdz_ciaglosc_remanentow(
        conn, 2024, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "pierwszy_rok"
    assert wynik.rok == 2024
    assert wynik.rok_poprzedni == 2023
    assert wynik.remanent_koncowy_poprzedni is None
    assert wynik.roznica is None


def test_rok_wczesniejszy_niz_pierwszy_rok_dzialalnosci_tez_pierwszy_rok(conn):
    """`rok <= pierwszy_rok_dzialalnosci`, nie tylko `==` — okno na
    literówkę w warunku brzegowym (`<` zamiast `<=`)."""
    wynik = kpir_model.sprawdz_ciaglosc_remanentow(
        conn, 2020, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "pierwszy_rok"


def test_brak_danych_gdy_remanent_koncowy_poprzedniego_roku_nie_zapisany(conn):
    """Rok 2025 ma poprzednika księgowo (firma działa od 2024), ale
    remanent koncowy 2024 jeszcze nie został zapisany — to NIE jest
    niezgodność (nie ma z czym porównać), tylko brak wiedzy. Zero nie
    jest podstawiane."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("500.00")
    )
    wynik = kpir_model.sprawdz_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "brak_danych"
    assert wynik.remanent_poczatkowy == Decimal("500.00")
    assert wynik.remanent_koncowy_poprzedni is None
    assert wynik.roznica is None


def test_brak_danych_gdy_remanent_poczatkowy_biezacego_roku_nie_zapisany(conn):
    """Symetryczny przypadek: remanent koncowy 2024 istnieje, ale
    remanent poczatkowy 2025 jeszcze nie zapisany."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    wynik = kpir_model.sprawdz_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "brak_danych"
    assert wynik.remanent_poczatkowy is None
    assert wynik.remanent_koncowy_poprzedni == Decimal("700.00")


def test_zgodne_gdy_wartosci_rowne(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("700.00")
    )
    wynik = kpir_model.sprawdz_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "zgodne"
    assert wynik.roznica == Decimal("0")


def test_niezgodne_gdy_wartosci_rozne_z_poprawna_roznica(conn):
    """`roznica = poczatkowy - koncowy_poprzedni`, dodatnia gdy
    początkowy jest wyższy (tak jak w tym teście: 750 - 700 = 50)."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("750.00")
    )
    wynik = kpir_model.sprawdz_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "niezgodne"
    assert wynik.roznica == Decimal("50.00")


# ---------------------------------------------------------------------
# kpir.model.sprawdz_i_odnotuj_ciaglosc_remanentow — ślad WYŁĄCZNIE przy
# niezgodności, nigdy przy zgodne/brak_danych/pierwszy_rok
# ---------------------------------------------------------------------


def test_odnotowuje_slad_w_dzienniku_tylko_gdy_niezgodne(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("750.00")
    )

    assert _wpisy_niezgodnosci(conn) == []
    wynik = kpir_model.sprawdz_i_odnotuj_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert wynik.stan == "niezgodne"
    wpisy = _wpisy_niezgodnosci(conn)
    assert len(wpisy) == 1
    assert wpisy[0][1] == "remanent"


def test_nie_odnotowuje_sladu_gdy_zgodne(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("700.00")
    )
    kpir_model.sprawdz_i_odnotuj_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert _wpisy_niezgodnosci(conn) == []


def test_nie_odnotowuje_sladu_gdy_brak_danych(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("500.00")
    )
    kpir_model.sprawdz_i_odnotuj_ciaglosc_remanentow(
        conn, 2025, pierwszy_rok_dzialalnosci=2024
    )
    assert _wpisy_niezgodnosci(conn) == []


def test_nie_odnotowuje_sladu_gdy_pierwszy_rok(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("1000.00")
    )
    kpir_model.sprawdz_i_odnotuj_ciaglosc_remanentow(
        conn, 2024, pierwszy_rok_dzialalnosci=2024
    )
    assert _wpisy_niezgodnosci(conn) == []


# ---------------------------------------------------------------------
# Wpięcie w zapisz_remanent_poczatkowy — sprawdza WSTECZ (rok vs rok-1)
# ---------------------------------------------------------------------


def test_zapisz_remanent_poczatkowy_bez_argumentu_pomija_sprawdzenie(conn):
    """`pierwszy_rok_dzialalnosci=None` (domyślne) — wstecznie zgodne dla
    wołających spoza `uslugi.kpir`, którzy nie znają roku startu."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("999.00")
    )
    assert _wpisy_niezgodnosci(conn) == []


def test_zapisz_remanent_poczatkowy_z_argumentem_odnotowuje_niezgodnosc_wstecz(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2025,
        data_spisu=date(2025, 1, 1),
        wartosc=Decimal("999.00"),
        pierwszy_rok_dzialalnosci=2024,
    )
    wpisy = _wpisy_niezgodnosci(conn)
    assert len(wpisy) == 1


def test_zapisz_remanent_poczatkowy_z_argumentem_nie_blokuje_niezgodnego_zapisu(conn):
    """Ostrzeżenie zostawiające ślad, nie odmowa — zapis
    remanentu MUSI się udać nawet przy niezgodności, bo właściciel może
    właśnie korygować rok poprzedni i inaczej nie miałby jak zapisać
    bieżącego."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    wpis_id = kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2025,
        data_spisu=date(2025, 1, 1),
        wartosc=Decimal("999.00"),
        pierwszy_rok_dzialalnosci=2024,
    )
    assert wpis_id is not None
    assert kpir_model.wartosc_remanentu(conn, 2025, "poczatkowy") == Decimal("999.00")


# ---------------------------------------------------------------------
# Wpięcie w zapisz_remanent_koncowy — sprawdza NAPRZÓD (rok+1 vs rok),
# bo remanenty mogą być wpisane w dowolnej kolejności
# ---------------------------------------------------------------------


def test_zapisz_remanent_koncowy_sprawdza_do_przodu_gdy_nastepny_rok_juz_ma_poczatkowy(conn):
    """Rzadki, ale możliwy porządek: remanent poczatkowy 2025 wpisany
    ZANIM remanent koncowy 2024 został zamknięty. Zapis koncowego 2024
    musi wtedy sprawdzić zgodność z już istniejącym poczatkowym 2025."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("999.00")
    )

    assert _wpisy_niezgodnosci(conn) == []
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2024,
        data_spisu=date(2024, 12, 31),
        wartosc=Decimal("700.00"),
        pierwszy_rok_dzialalnosci=2024,
    )
    wpisy = _wpisy_niezgodnosci(conn)
    assert len(wpisy) == 1


def test_zapisz_remanent_koncowy_bez_nastepnego_roku_to_brak_danych_bez_sladu(conn):
    """Zwykły, najczęstszy porządek: koncowy roku N zapisywany zanim
    ktokolwiek wie cokolwiek o roku N+1 — to `brak_danych`, nie
    niezgodność, więc żadnego śladu."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=2024,
        data_spisu=date(2024, 12, 31),
        wartosc=Decimal("700.00"),
        pierwszy_rok_dzialalnosci=2024,
    )
    assert _wpisy_niezgodnosci(conn) == []


def test_zapisz_remanent_koncowy_bez_argumentu_pomija_sprawdzenie(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2024, data_spisu=date(2024, 1, 1), wartosc=Decimal("100.00")
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2025, data_spisu=date(2025, 1, 1), wartosc=Decimal("999.00")
    )
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=2024, data_spisu=date(2024, 12, 31), wartosc=Decimal("700.00")
    )
    assert _wpisy_niezgodnosci(conn) == []
