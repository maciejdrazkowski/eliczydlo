"""Ekran „VAT-UE” w oknie: stan okresu z tego samego adaptera co strona i
odmowa złego id faktury bez zapisu.

MUTACJA-DOWOD: w `gui/screens/vat_ue.py::ustaw_posrednika` usunięcie sprawdzenia
`isdigit()` → czerwony `test_posrednik_bez_numeru_faktury_nie_idzie_do_bazy`.
"""

from __future__ import annotations

import pytest

from eliczydlo.gui.screens.vat_ue import _POL_STAN, EkranVatUe

pytestmark = pytest.mark.gui


def test_posrednik_bez_numeru_faktury_nie_idzie_do_bazy(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._faktura_id.setText("abc")
    ekran.ustaw_posrednika()

    assert "numer id faktury" in ekran._wynik.toPlainText()
    assert ekran._przycisk_posrednik.isEnabled(), "odmowa nie może zostawić ekranu zajętego"


def test_stan_okresu_bez_informacji_pokazuje_pusty_wynik_z_adaptera(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._okres.setText("2026-09")
    with pomost_zadan.czekaj_na(qtbot, _POL_STAN, timeout=5000):
        ekran.pokaz_stan()

    assert ekran._tabela.rowCount() == 0
    assert "nie wygenerowano jeszcze informacji" in ekran._wynik.toPlainText()
