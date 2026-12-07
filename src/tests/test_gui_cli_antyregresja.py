"""Test antyregresyjny GUI kontra CLI ("dla
tego samego zestawu danych wynik z GUI i wynik z CLI są identyczne").

GUI nie liczy żadnej kwoty samo — ten test sprawdza to
MECHANICZNIE: dla tej samej bazy, `kpir.widok.wiersze_roku` (źródło
danych `ekran_ksiega`/`ModelKsiegi`, czyli GUI) i `kpir.eksport.
eksportuj_kpir` (źródło `dane/eksport/kpir-{rok}.csv`, czyli to, co
widzi CLI/audyt) muszą dać DOKŁADNIE te same kwoty dla każdego wiersza —
gdyby GUI liczyło cokolwiek samo (np. inne zaokrąglenie), ten test by
się rozjechał."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.kpir import eksport as kpir_eksport
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import widok as kpir_widok


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_gui_i_cli_dają_te_same_kwoty_dla_tych_samych_danych(conn, tmp_path):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("1234.56")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("1000.33"),
        nip_pracodawcow=[],
    )

    # Ścieżka GUI: kpir.widok.wiersze_roku — to, co ModelKsiegi pokazuje.
    wiersze_gui = kpir_widok.wiersze_roku(conn, 2026)

    # Ścieżka CLI: kpir.eksport.eksportuj_kpir — to samo wywołanie,
    # którego używa `uslugi.eksport.eksportuj_po_zmianie` (CLI i uslugi).
    sciezka_csv = tmp_path / "kpir-2026.csv"
    kpir_eksport.eksportuj_kpir(conn, 2026, sciezka_csv)

    with sciezka_csv.open(encoding="utf-8", newline="") as f:
        wiersze_cli = list(csv.DictReader(f))

    assert len(wiersze_gui) == len(wiersze_cli) == 2

    for w_gui, w_cli in zip(wiersze_gui, wiersze_cli):
        # kol.9-16, 18: GUI formatuje Decimal przez core.kwoty (domena);
        # CLI/eksport pisze str(Decimal) surowo (kpir.eksport). Oba
        # muszą reprezentować DOKŁADNIE tę samą wartość liczbową.
        assert Decimal(w_cli["Wartość sprzedanych towarów i usług"]) == (
            w_gui.kol9_wartosc_sprzedanych_towarow
        )
        assert Decimal(w_cli["Razem przychód"]) == w_gui.kol11_razem_przychod
        assert Decimal(w_cli["Zakup towarów handlowych i materiałów wg cen zakupu"]) == (
            w_gui.kol12_zakup_towarow
        )
        assert Decimal(w_cli["Razem wydatki"]) == w_gui.kol16_razem_wydatki
        # formatuj_kwote(gui) i str(Decimal)(cli) muszą się zgadzać co
        # do wartości liczbowej — sprawdzone przez porównanie Decimal,
        # nie napisów (separator dziesiętny różni się celowo: CLI pisze
        # kropkę, core.kwoty.formatuj_kwote pisze przecinek dla
        # człowieka — to NIE jest rozjazd liczbowy).
        assert formatuj_kwote(w_gui.kol11_razem_przychod) == formatuj_kwote(
            Decimal(w_cli["Razem przychód"])
        )
        assert w_cli["Data zdarzenia gospodarczego"] == w_gui.data_zdarzenia
        assert int(w_cli["Lp."]) == w_gui.lp
