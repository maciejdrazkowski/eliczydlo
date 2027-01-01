"""Migracja 0411: stan cywilny `slub_w_trakcie_roku` w tabeli `zeznanie_pit36_dane`.

Przebudowa zmienia tylko CHECK kolumny `stan_cywilny`. Test sprawdza, że dane zapisane przed migracją
zostają, że kolumny, ich kolejność i wyzwalacze są takie same, że nowy stan przechodzi, a nieznany odmawia,
i że wyzwalacz `entity_id` działa dalej na nowej tabeli.

Dane fikcyjne: NIP testowy z konftestu, nazwisko i adres wymyślone.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

NOWA = "0411_pit36_stan_slub_w_trakcie_roku"


def _baza_przed_0411(tmp_path: Path) -> sqlite3.Connection:
    """Baza z migracjami sprzed 0411: CHECK `stan_cywilny` jeszcze nie zna nowego stanu."""
    katalog = tmp_path / "przed0411"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < NOWA:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0411.db")
    db.migruj(conn, katalog=katalog)
    oznacz_podmiot(conn)
    return conn


def _wstaw(conn: sqlite3.Connection, rok: int, **kolumny: object) -> None:
    dane = {
        "rok": rok,
        "wojewodztwo": "mazowieckie",
        "powiat": "Testowy",
        "gmina": "Testowa",
        "miejscowosc": "Testowo",
        "kod_pocztowy": "00-001",
        "nr_domu": "1",
        **kolumny,
    }
    conn.execute(
        f"INSERT INTO zeznanie_pit36_dane ({', '.join(dane)}) VALUES ({', '.join('?' for _ in dane)})",
        tuple(dane.values()),
    )
    conn.commit()


def _schemat(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute("PRAGMA table_info(zeznanie_pit36_dane)").fetchall()


def _wiersze(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute("SELECT * FROM zeznanie_pit36_dane ORDER BY rok").fetchall()


def _nazwy(conn: sqlite3.Connection, typ: str) -> list[str]:
    return [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = ? AND tbl_name = 'zeznanie_pit36_dane' ORDER BY name",
            (typ,),
        )
    ]


def test_migracja_zachowuje_wiersze_kolumny_i_wyzwalacze(tmp_path):
    """Wiersz `inny` i wiersz z pełnym małżonkiem i dochodem osobno przechodzą bez zmian, z tymi samymi
    kolumnami w tej samej kolejności i z tym samym wyzwalaczem."""
    conn = _baza_przed_0411(tmp_path)
    _wstaw(conn, 2025, stan_cywilny="inny")
    _wstaw(
        conn,
        2026,
        stan_cywilny="malzenstwo_caly_rok",
        malzonek_identyfikator=NIP_TESTOWY,
        malzonek_rodzaj_identyfikatora="nip",
        malzonek_imie="Anna",
        malzonek_nazwisko="Testowa",
        malzonek_data_urodzenia="1980-02-03",
        malzonek_przychod_grosze=9000000,
        malzonek_koszty_grosze=0,
        malzonek_zaliczka_zl=1200,
        malzonek_skladki_spoleczne_grosze=100000,
        malzonek_sposob_zaliczek="miesieczne",
        malzonek_osobno_dochod_grosze=6200000,
        malzonek_osobno_skladki_grosze=0,
    )
    schemat_przed = _schemat(conn)
    wiersze_przed = _wiersze(conn)
    triggery_przed = _nazwy(conn, "trigger")
    indeksy_przed = _nazwy(conn, "index")

    db.migruj(conn)

    assert _schemat(conn) == schemat_przed
    assert _wiersze(conn) == wiersze_przed
    assert _nazwy(conn, "trigger") == triggery_przed == ["trg_zeznanie_pit36_dane_entity_id"]
    assert _nazwy(conn, "index") == indeksy_przed


def test_nowy_stan_przechodzi_a_nieznany_odmawia(tmp_path):
    """Po migracji `slub_w_trakcie_roku` przechodzi CHECK, a wartość spoza listy stanów odmawia."""
    conn = _baza_przed_0411(tmp_path)
    _wstaw(conn, 2025, stan_cywilny="inny")
    db.migruj(conn)

    conn.execute("UPDATE zeznanie_pit36_dane SET stan_cywilny = 'slub_w_trakcie_roku' WHERE rok = 2025")
    assert conn.execute("SELECT stan_cywilny FROM zeznanie_pit36_dane WHERE rok = 2025").fetchone() == (
        "slub_w_trakcie_roku",
    )

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE zeznanie_pit36_dane SET stan_cywilny = 'wdowa' WHERE rok = 2025")


def test_wyzwalacz_entity_id_dziala_na_przebudowanej_tabeli(tmp_path):
    """Wiersz wstawiony po migracji bez `entity_id` dostaje identyfikator podmiotu, jak przed przebudową."""
    conn = _baza_przed_0411(tmp_path)
    db.migruj(conn)
    podmiot = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]

    _wstaw(conn, 2027, stan_cywilny="slub_w_trakcie_roku")

    assert conn.execute("SELECT entity_id FROM zeznanie_pit36_dane WHERE rok = 2027").fetchone() == (podmiot,)
