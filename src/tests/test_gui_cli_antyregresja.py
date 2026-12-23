"""Test antyregresyjny okno kontra CLI ("dla tego samego zestawu danych wynik z okna i wynik z CLI są identyczne").

Okno liczy samo tylko formatowanie: `gui.model_ksiegi.ModelKsiegi` zamienia `WierszKpir` na napisy przez
`core.kwoty.formatuj_kwote` i niczego nie zaokrągla. Ten test buduje model z `kpir.widok.wiersze_roku` (to samo
źródło co ekran Księga) i porównuje `DisplayRole` każdej kolumny kwotowej z plikiem `kpir-{rok}.csv` z
`kpir.eksport.eksportuj_kpir`, czyli tym, co widzi CLI. Dane mają różne, niezerowe kwoty w kol. 10, 12, 13, 14,
15 i 18 oraz w sumach narastająco, więc zamiana dwóch kolumn w mapowaniu modelu zaczerwieni test.
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test okna wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import Qt  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.kwoty import formatuj_kwote  # noqa: E402
from eliczydlo.gui.model_ksiegi import ModelKsiegi  # noqa: E402
from eliczydlo.kpir import eksport as kpir_eksport  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from eliczydlo.kpir import widok as kpir_widok  # noqa: E402

#: Indeksy kolumn KPIR w modelu i w CSV (ta sama kolejność `kpir.kolumny.KOLUMNY`).
_IDX_KOL10 = 9
_IDX_KOL12 = 11
_IDX_KOL13 = 12
_IDX_KOL14 = 13
_IDX_KOL15 = 14
_IDX_KOL18 = 17
#: Kolumny kwotowe wzoru KPIR (kol. 9-16 i 18). Kol. 17 „wolna” jest pusta.
_KWOTOWE_KPIR = (8, 9, 10, 11, 12, 13, 14, 15, 17)
_IDX_KOL_WOLNA = 16
#: Dwie sumy narastająco dołożone przez GUI: nie są w CSV, porównuje się je z `WierszKpir`.
_IDX_PRZYCHOD_NARASTAJACO = 19
_IDX_KOSZTY_NARASTAJACO = 20


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zasiej_wpis_z_kwotami_kolumn_kosztowych(conn: sqlite3.Connection) -> None:
    """Wpis sierpnia z różnymi, niezerowymi kwotami w kol. 10, 12, 13, 14, 15 i 18. Kol. 11 i 16 to sumy
    (kol. 9 + 10 i kol. 14 + 15), więc wartości są spójne z `kpir.kolumny` (walidacja zapisu je wymaga)."""
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
            kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
            zrodlo_typ, zrodlo_id
        ) VALUES (
            2026, 3, '2026-08', '2026-08-25', 'DOW-2', 'Kwoty kolumn kosztowych i przychodu pozostałego',
            '0', '250.10', '250.10',
            '310.07', '45.50', '600.00',
            '120.25', '720.25', '99.99',
            'dowod_wewnetrzny', NULL
        )
        """
    )
    conn.commit()


def test_model_ksiegi_pokazuje_te_same_kwoty_co_csv_cli(conn, tmp_path):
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
    _zasiej_wpis_z_kwotami_kolumn_kosztowych(conn)

    # Ścieżka okna: ModelKsiegi z wierszy `kpir.widok.wiersze_roku`, czyli to, co pokazuje ekran Księga.
    model = ModelKsiegi(kpir_widok.wiersze_roku(conn, 2026))

    # Ścieżka CLI: kpir.eksport.eksportuj_kpir — to samo wywołanie, którego używa `uslugi.eksport.eksportuj_po_zmianie`.
    sciezka_csv = tmp_path / "kpir-2026.csv"
    kpir_eksport.eksportuj_kpir(conn, 2026, sciezka_csv)
    with sciezka_csv.open(encoding="utf-8", newline="") as f:
        wiersze_csv = list(csv.reader(f))
    naglowek, dane_cli = wiersze_csv[0], wiersze_csv[1:]

    assert naglowek[_IDX_KOL10] == "Pozostałe przychody"
    assert naglowek[_IDX_KOL12] == "Zakup towarów handlowych i materiałów wg cen zakupu"
    assert naglowek[_IDX_KOL18] == "Koszty działalności badawczo-rozwojowej"
    assert model.rowCount() == len(dane_cli) == 3
    assert model.columnCount() == len(naglowek) + 2

    # Wpis z kwotami kolumn kosztowych: wartości z CSV są takie, jak zasiane (różne i niezerowe).
    seed = dane_cli[2]
    assert [Decimal(seed[i]) for i in (_IDX_KOL10, _IDX_KOL12, _IDX_KOL13, _IDX_KOL14, _IDX_KOL15, _IDX_KOL18)] == [
        Decimal("250.10"),
        Decimal("310.07"),
        Decimal("45.50"),
        Decimal("600.00"),
        Decimal("120.25"),
        Decimal("99.99"),
    ]

    for r, wiersz_cli in enumerate(dane_cli):
        for c in _KWOTOWE_KPIR:
            assert model.data(model.index(r, c), Qt.ItemDataRole.DisplayRole) == formatuj_kwote(
                Decimal(wiersz_cli[c])
            ), (r, naglowek[c])
        assert model.data(model.index(r, _IDX_KOL_WOLNA), Qt.ItemDataRole.DisplayRole) == ""

        wiersz = model.wiersz(r)
        assert model.data(
            model.index(r, _IDX_PRZYCHOD_NARASTAJACO), Qt.ItemDataRole.DisplayRole
        ) == formatuj_kwote(wiersz.przychod_narastajaco)
        assert model.data(
            model.index(r, _IDX_KOSZTY_NARASTAJACO), Qt.ItemDataRole.DisplayRole
        ) == formatuj_kwote(wiersz.koszty_narastajaco)
