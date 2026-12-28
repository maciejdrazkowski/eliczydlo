"""Lista miesięcy na Zamknięciach idzie za miesiącem nagłówka.

Przed poprawką `ustaw_okres` tylko zapisywał miesiąc, a lista wybierała poprzednią pozycję.
Nagłówek pokazywał inny miesiąc niż ten, na którym stały kroki i przycisk „Zamknij miesiąc”.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens import zamkniecia as ekran_modul  # noqa: E402
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from tests.test_gui_zamkniecia import ROK, _uruchom_watek, _wpis_kosztowy  # noqa: E402


def test_ustaw_okres_przestawia_liste_i_stan_na_miesiac_naglowka(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _sciezka = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        ekran = EkranZamkniecia(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.ustaw_okres(f"{ROK}-01")
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._tabela_miesiac.rowCount() == 7, timeout=5000)

        # Nagłówek zmienia miesiąc na styczeń: lista i stan muszą pokazać styczeń, nie domyślny grudzień.
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STAN_MIESIACA, timeout=5000):
            ekran.ustaw_okres(f"{ROK}-01")
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._stan_miesiaca is not None, timeout=5000)

        assert ekran._selektor_miesiaca.currentText() == f"{ROK}-01"
        assert ekran._stan_miesiaca.okres == f"{ROK}-01"
    finally:
        watek.zatrzymaj()
        watek.wait()
