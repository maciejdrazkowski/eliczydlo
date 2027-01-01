"""Zapisy rdzenia przy każdej formie i statusie VAT: `osoba_id` rozdziela oświadczenie, kwotę i wpłatę (N10-1-1, punkt 10)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata
from eliczydlo.moduly.rdzen.usluga_zapisy import (
    kwota_wpisana,
    oswiadczenie,
    wplaty,
    wpisz_kwote,
    zapisz_oswiadczenie,
    zapisz_wplate,
)
from eliczydlo.silnik.firma import Forma, Ksiega, Opodatkowanie, StatusVat
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.rdzen.test_zapisy import DZIS, FORMY_I_VAT, ROK_2026, _osoba, _w_firmie


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "osoby-formy.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.mark.parametrize(("forma", "opodatkowanie", "ksiega", "vat"), FORMY_I_VAT)
def test_oswiadczenie_kwota_i_wplata_rozdzielaja_wspolnikow(
    conn: sqlite3.Connection,
    forma: Forma,
    opodatkowanie: Opodatkowanie,
    ksiega: Ksiega,
    vat: StatusVat,
) -> None:
    k = _w_firmie(kontekst_testowy(conn), forma, opodatkowanie, ksiega, vat)
    pierwsza = _osoba(conn)
    druga = _osoba(conn)

    # Ten sam rodzaj, kod i okres dla dwóch osób: każda ma swój wpis, firma żadnego
    zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "tak", None, pierwsza)
    zapisz_oswiadczenie(k, "pit.forma", "forma", ROK_2026, "nie", None, druga)
    wpis_pierwszej = oswiadczenie(k, "pit.forma", "forma", ROK_2026, pierwsza)
    wpis_drugiej = oswiadczenie(k, "pit.forma", "forma", ROK_2026, druga)
    assert wpis_pierwszej is not None and wpis_pierwszej.wartosc == "tak"
    assert wpis_drugiej is not None and wpis_drugiej.wartosc == "nie"
    assert oswiadczenie(k, "pit.forma", "forma", ROK_2026) is None

    wpisz_kwote(k, "pit.skladki", "zdrowotna", ROK_2026, Decimal("100.00"), "test", pierwsza)
    wpisz_kwote(k, "pit.skladki", "zdrowotna", ROK_2026, Decimal("200.00"), "test", druga)
    assert kwota_wpisana(k, "pit.skladki", "zdrowotna", ROK_2026, pierwsza) == Decimal("100.00")
    assert kwota_wpisana(k, "pit.skladki", "zdrowotna", ROK_2026, druga) == Decimal("200.00")
    assert kwota_wpisana(k, "pit.skladki", "zdrowotna", ROK_2026) is None

    zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-12", Decimal("100.00"), osoba_id=pierwsza))
    zapisz_wplate(k, NowaWplata("zus_zdrowotna", DZIS, "2026-12", Decimal("200.00"), osoba_id=druga))
    assert [w.kwota for w in wplaty(k, "zus_zdrowotna", 2026, osoba_id=pierwsza)] == [Decimal("100.00")]
    assert [w.kwota for w in wplaty(k, "zus_zdrowotna", 2026, osoba_id=druga)] == [Decimal("200.00")]
    assert wplaty(k, "zus_zdrowotna", 2026) == ()


def test_osoba_id_jest_w_tabelach_wplaty_zlozenia_i_wspolnika(conn: sqlite3.Connection) -> None:
    # Migracja 0003 dodaje osoba_id do tych trzech tabel; bez niej rozdzielenie przez osobę się nie uda
    for tabela in ("wplata", "zlozenie", "wspolnik"):
        kolumny = {str(w[1]) for w in conn.execute(f"PRAGMA table_info({tabela})")}
        assert "osoba_id" in kolumny, f"{tabela} nie ma osoba_id"
