"""Korekta nabycia z okna VAT-UE: formularz idzie tą samą usługą co wiersz poleceń (reguła 4 `AGENTS.md`).

Fikstury okna i odczyt bazy są z `test_gui_vat_ue`, bo to ten sam ekran i ta sama baza testowa.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test okna VAT-UE wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db  # noqa: E402
from eliczydlo.gui.screens.vat_ue import _POL_KOREKTA_NABYCIA, EkranVatUe  # noqa: E402
from tests.test_gui_vat_ue import _wiersze, _wnt_w_bazie, watek_gotowy  # noqa: E402

_ZAPYTANIE_KOREKT = "SELECT koryguje_id, okres, dowod, data_obowiazku, data_wystawienia, netto_pln, podatek_pln FROM rejestr_vat_nabycie_towarow WHERE koryguje_id IS NOT NULL"


def _zloz_jpk_v7m(sciezka_bazy, okres: str) -> None:
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('inny', 'JPK_V7M', ?, '2026-10-20', 'przyjete', 'recznie')",
            (okres,),
        )
        conn.commit()
    finally:
        conn.close()


def _wypelnij_korekte(
    ekran: EkranVatUe, *, nabycie_id: int, kwota: str, przyczyna: str, data_przyczyny: str, potwierdzenie: bool
) -> None:
    pola = ekran._korekta_nabycia.pola
    pola["nabycie"].setText(str(nabycie_id))
    pola["dowod"].setText("DE-KOR/2026/9")
    pola["data"].setText("2026-09-25")
    pola["kwota"].setText(kwota)
    pola["data_przyczyny"].setText(data_przyczyny)
    ekran._korekta_nabycia.przyczyna.setCurrentIndex(ekran._korekta_nabycia.przyczyna.findData(przyczyna))
    ekran._korekta_nabycia.potwierdzenie.setChecked(potwierdzenie)


def test_korekta_z_okna_nie_z_data_przyczyny_w_zlozonym_okresie_zapisuje_wiersz(
    qtbot, tmp_path, watek_gotowy, pomost_zadan
):
    """„nie”, data przyczyny 20.09.2026 i potwierdzenie JPK zapisują wiersz w okresie przyczyny, czyli w złożonym
    wrześniu: 200 EUR x 4,30 = 860,00 zł netto, VAT 23 % = 197,80 zł (ujemnie), koryguje nabycie id=1."""
    cfg, watek = watek_gotowy
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    _zloz_jpk_v7m(tmp_path / "test.db", "2026-09")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_korekte(
        ekran, nabycie_id=nabycie_id, kwota="200", przyczyna="nie", data_przyczyny="2026-09-20", potwierdzenie=True
    )

    with pomost_zadan.czekaj_na(qtbot, _POL_KOREKTA_NABYCIA, timeout=5000):
        ekran.zapisz_korekte_nabycia()

    assert "Korekta zapisana w okresie 2026-09" in ekran._wynik.toPlainText()
    assert _wiersze(tmp_path / "test.db", _ZAPYTANIE_KOREKT) == [
        (nabycie_id, "2026-09", "DE-KOR/2026/9", "2026-09-20", "2026-09-25", "-860.00", "-197.80")
    ]
    assert not ekran._korekta_nabycia.potwierdzenie.isChecked()


def test_korekta_z_okna_w_zlozonym_okresie_bez_potwierdzenia_odmawia_bez_zapisu(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Bez zaznaczonego potwierdzenia okno pokazuje odmowę z kodem, a wiersz korekty nie powstaje."""
    cfg, watek = watek_gotowy
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    _zloz_jpk_v7m(tmp_path / "test.db", "2026-09")
    bledy: list[BaseException] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_ue.pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek)
    )
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_korekte(
        ekran, nabycie_id=nabycie_id, kwota="200", przyczyna="nie", data_przyczyny="2026-09-20", potwierdzenie=False
    )

    ekran.zapisz_korekte_nabycia()

    qtbot.waitUntil(lambda: bool(bledy), timeout=5000)
    assert bledy[0].kod == "rejestr_vat.nabycie_okres_zlozony"
    assert "Nic nie zapisano" in ekran._wynik.toPlainText()
    assert _wiersze(tmp_path / "test.db", _ZAPYTANIE_KOREKT) == []


def test_korekta_z_okna_bez_kwoty_odmawia_i_nic_nie_zapisuje(qtbot, tmp_path, watek_gotowy, monkeypatch):
    """Pusta kwota w formularzu to odmowa z komunikatem, a nie zapis z zerem albo domyślną wartością."""
    cfg, watek = watek_gotowy
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    bledy: list[BaseException] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.vat_ue.pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek)
    )
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_korekte(ekran, nabycie_id=nabycie_id, kwota="", przyczyna="tak", data_przyczyny="", potwierdzenie=False)

    ekran.zapisz_korekte_nabycia()

    qtbot.waitUntil(lambda: bool(bledy), timeout=5000)
    assert "Podaj kwotę" in str(bledy[0])
    assert "Podaj kwotę" in ekran._wynik.toPlainText()
    assert _wiersze(tmp_path / "test.db", _ZAPYTANIE_KOREKT) == []
