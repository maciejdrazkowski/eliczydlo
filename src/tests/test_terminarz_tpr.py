"""Przypomnienie o informacji TPR (art. 23zf ust. 1 pkt 2 ustawy o PIT) w
terminarzu JDG: rok ze znacznikiem TP → termin 30.11.R+1 (przesuwany na
dzień roboczy), rok bez znacznika → brak, spółka → brak."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.terminarz import najblizsze, tpr_jdg
from eliczydlo.uslugi import tpr as uslugi_tpr


def _cfg(forma_prawna: str | None) -> Konfiguracja:
    firma: dict[str, Any] = {} if forma_prawna is None else {"forma_prawna": forma_prawna}
    return cast(Konfiguracja, SimpleNamespace(dane_surowe={"firma": firma}))


@pytest.fixture
def conn(tmp_path: Path):
    # Prawdziwy schemat z migracji: zapytanie łączy rejestr z fakturą (korekty).
    c = db.polacz(tmp_path / "eliczydlo.db")
    db.migruj(c)
    yield c
    c.close()


def _wstaw(c: sqlite3.Connection, okres: str, tp: int, *, korekta_do: int | None = None) -> int:
    """Wiersz rejestru sprzedaży z fakturą; `korekta_do` = id faktury korygowanej
    (wtedy seria FK, TypKorekty=2). Zwraca id faktury."""
    seria = "FK" if korekta_do is not None else "FV"
    rok = int(okres[:4])
    nr = c.execute(
        "SELECT COUNT(*) + 1 FROM faktura_sprzedazy WHERE seria = ? AND rok = ?", (seria, rok)
    ).fetchone()[0]
    numer = f"{seria}/{rok}/{nr}"
    fid = c.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, koryguje_fakture_id, "
        "typ_korekty) VALUES (?, ?, ?, ?, ?, ?)",
        (numer, rok, nr, seria, korekta_do, 2 if korekta_do is not None else None),
    ).lastrowid
    c.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, tp) "
        "VALUES (?, ?, '1111111111', 'Nabywca', ?, ?, ?)",
        (okres, fid, numer, f"{okres}-15", tp),
    )
    assert fid is not None
    return fid


def _tpr(od: date, terminy: list[tuple[date, str]]):
    return najblizsze(od, reguly_cykliczne=(), terminy_jednorazowe=terminy)


def test_rok_ze_znacznikiem_tp_daje_pozycje_30_11_nastepnego_roku(conn):
    _wstaw(conn, "2026-03", 1)
    terminy = _tpr(date(2026, 10, 27), uslugi_tpr.terminy_tpr(_cfg("jdg"), conn))
    assert len(terminy) == 1
    assert terminy[0].data == date(2027, 11, 30)  # wtorek, bez przesunięcia
    assert terminy[0].data_ustawowa == date(2027, 11, 30)
    assert terminy[0].opis.startswith("Informacja TPR za 2026 r.")
    assert "znacznik TP" in terminy[0].opis


def test_rok_bez_znacznika_tp_nie_daje_pozycji(conn):
    _wstaw(conn, "2026-03", 0)
    assert uslugi_tpr.terminy_tpr(_cfg("jdg"), conn) == []


def test_tylko_lata_ze_znacznikiem(conn):
    _wstaw(conn, "2025-12", 1)
    _wstaw(conn, "2026-01", 0)
    _wstaw(conn, "2027-02", 1)
    _wstaw(conn, "2027-05", 1)
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2025, 2027]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2026, 11, 30), date(2028, 11, 30)]


def test_korekta_z_tp_w_kolejnym_roku_nie_daje_terminu_za_ten_rok(conn):
    pierwotna = _wstaw(conn, "2026-12", 1)
    _wstaw(conn, "2027-01", 1, korekta_do=pierwotna)  # korekta in minus, TypKorekty=2
    assert uslugi_tpr.lata_ze_znacznikiem_tp(conn) == [2026]
    daty = [d for d, _ in uslugi_tpr.terminy_tpr(_cfg("jdg"), conn)]
    assert daty == [date(2027, 11, 30)]


def test_brak_pola_forma_prawna_to_tor_jdg(conn):
    _wstaw(conn, "2026-03", 1)
    assert len(uslugi_tpr.terminy_tpr(_cfg(None), conn)) == 1


def test_spolka_nie_dostaje_pozycji(conn):
    _wstaw(conn, "2026-03", 1)
    assert uslugi_tpr.terminy_tpr(_cfg("sp_zoo"), conn) == []


def test_termin_przypadajacy_w_weekend_jest_przesuwany():
    # Rok 2029: 30.11.2030 to sobota -> poniedziałek 2.12.2030.
    assert date(2030, 11, 30).weekday() == 5
    terminy = najblizsze(
        date(2030, 1, 1), reguly_cykliczne=(), terminy_jednorazowe=tpr_jdg([2029])
    )
    assert terminy[0].data == date(2030, 12, 2)
    assert terminy[0].data_ustawowa == date(2030, 11, 30)


def test_minionego_terminu_nie_ma_na_liscie():
    terminy = najblizsze(
        date(2027, 12, 1), reguly_cykliczne=(), terminy_jednorazowe=tpr_jdg([2026])
    )
    assert terminy == []
