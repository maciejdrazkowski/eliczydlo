"""Testy `kpir.widok` — wiersze KPIR gotowe do tabeli GUI (
ekran Księga), z sumami narastająco."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import widok as kpir_widok
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_wiersze_roku_pusta_ksiega(conn):
    assert kpir_widok.wiersze_roku(conn, 2026) == ()


def test_wiersze_roku_narastajaco(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura 1",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura 2",
        kwota_netto=Decimal("500.00"),
        nip_pracodawcow=[],
    )

    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    assert len(wiersze) == 3
    assert [w.lp for w in wiersze] == [1, 2, 3]
    # remanent (0) -> przychód narastająco 0
    assert wiersze[0].przychod_narastajaco == Decimal("0")
    # + 1000
    assert wiersze[1].przychod_narastajaco == Decimal("1000.00")
    # + 500 -> 1500
    assert wiersze[2].przychod_narastajaco == Decimal("1500.00")
    assert all(w.koszty_narastajaco == Decimal("0") for w in wiersze)
    assert all(w.zamkniety is False for w in wiersze)


def test_wiersze_roku_zamkniety_miesiac_oznaczony(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-07")

    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    assert wiersze[0].zamkniety is True


def test_wiersze_roku_koszty_odejmuja_wynagrodzenie_w_naturze(conn):
    # Lista płac 4826,00 wchodzi do kol. 16 (kol. 14 + kol. 15 = 4826,00). Natura 1000,00 jest
    # już w innej kolumnie kosztu, więc koszty narastająco = 0,00 + 0,00 + 4826,00 - 1000,00 = 3826,00.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wpis = kpir_model.zaksieguj_wynagrodzenia_listy(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 31),
        numer_dowodu="Lista płac nr 1",
        opis="Lista płac nr 1 za 08.2026",
        kol14=Decimal("4826.00"),
        zrodlo_id=1,
    )
    kpir_model.ustaw_wynagrodzenie_natura(conn, wpis, Decimal("1000.00"))

    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    assert wiersze[-1].koszty_narastajaco == Decimal("3826.00")
    assert wiersze[-1].wynagrodzenie_natura == Decimal("1000.00")


def test_miesiace_dostepne(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura",
        kwota_netto=Decimal("500.00"),
        nip_pracodawcow=[],
    )
    assert kpir_widok.miesiace_dostepne(conn, 2026) == ("2026-07", "2026-09")


def _wpis_kosztowy(conn: sqlite3.Connection, lp: int, miesiac: str, **kwoty: str) -> int:
    """Surowy wpis KPiR z kosztami; kolumny niepodane zostają zerem."""
    kolumny = {
        "kol9_wartosc_sprzedanych_towarow": "0",
        "kol10_pozostale_przychody": "0",
        "kol11_razem_przychod": "0",
        "kol12_zakup_towarow": "0",
        "kol13_koszty_uboczne_zakupu": "0",
        "kol14_wynagrodzenia": "0",
        "kol15_pozostale_wydatki": "0",
        "kol16_razem_wydatki": "0",
        "kol18_koszty_br": "0",
    }
    kolumny.update(kwoty)
    cur = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, "
        + ", ".join(kolumny)
        + ", zrodlo_typ) VALUES (?, ?, ?, ?, ?, "
        + ", ".join("?" for _ in kolumny)
        + ", 'dowod_wewnetrzny')",
        (2026, lp, miesiac, f"{miesiac}-10", f"Wpis testowy {lp}", *kolumny.values()),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def test_wiersze_roku_koszty_narastajaco_z_kol12_13_16_i_natura(conn):
    # Wiersz 2: kol. 12 1000,00 + kol. 13 200,00 + kol. 16 300,00 (kol. 15) = 1500,00.
    # Wiersz 3: kol. 12 500,00 + kol. 13 50,00 + kol. 16 1500,00 (kol. 14) - natura 400,00 = 1650,00.
    # Narastająco po wierszu 3: 1500,00 + 1650,00 = 3150,00. Bez natury 3550,00, bez kol. 13 2900,00.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    _wpis_kosztowy(conn, 2, "2026-08", kol12_zakup_towarow="1000.00", kol13_koszty_uboczne_zakupu="200.00", kol15_pozostale_wydatki="300.00", kol16_razem_wydatki="300.00")
    wpis_z_natura = _wpis_kosztowy(
        conn,
        3,
        "2026-08",
        kol12_zakup_towarow="500.00",
        kol13_koszty_uboczne_zakupu="50.00",
        kol14_wynagrodzenia="1500.00",
        kol16_razem_wydatki="1500.00",
    )
    kpir_model.ustaw_wynagrodzenie_natura(conn, wpis_z_natura, Decimal("400.00"))

    wiersze = kpir_widok.wiersze_roku(conn, 2026)
    assert [w.koszty_narastajaco for w in wiersze] == [
        Decimal("0"),
        Decimal("1500.00"),
        Decimal("3150.00"),
    ]
    assert wiersze[2].wynagrodzenie_natura == Decimal("400.00")
