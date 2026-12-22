"""Testy `kpir.widok` — wiersze KPIR gotowe do tabeli GUI (
ekran Księga), z sumami narastająco."""

from __future__ import annotations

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
