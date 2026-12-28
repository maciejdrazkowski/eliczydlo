"""Zmiana miesiąca w nagłówku zrzuca wynik poprzedniego miesiąca na ekranie.

Ekrany przyjmują miesiąc przez `ustaw_okres` i nic nie czytają. Bez czyszczenia pod nowym
miesiącem zostają wydruk, kwoty i SHA starego, a przycisk zapisu działa na tym, co widać.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens.vat_ue import EkranVatUe  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from tests.test_gui_vat_ue import watek_gotowy  # noqa: F401,E402


def test_vat_ue_nowy_miesiac_zrzuca_wydruk_i_pola_odnotowania(qtbot, pomost_zadan, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran.ustaw_okres("2026-10")
    ekran._wynik.setPlainText("wydruk października")
    ekran._sha.setText("a" * 64)
    ekran._zlozono.setText("tak")
    ekran._identyfikator.setText("ID-10")

    ekran.ustaw_okres("2026-11")

    assert ekran._wynik.toPlainText() == ""
    assert ekran._sha.text() == ""
    assert ekran._zlozono.text() == ""
    assert ekran._identyfikator.text() == ""


def test_vat_ue_ten_sam_miesiac_nie_zrzuca_wyniku(qtbot, pomost_zadan, watek_gotowy):
    """Ponowne ustawienie tego samego miesiąca (np. przy odświeżeniu) nie kasuje wyniku."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran.ustaw_okres("2026-10")
    ekran._wynik.setPlainText("wydruk października")

    ekran.ustaw_okres("2026-10")

    assert ekran._wynik.toPlainText() == "wydruk października"


def test_wspolnicy_nowy_miesiac_czysci_wpisane_skladki(qtbot, pomost_zadan, watek_gotowy):
    """Składki wpisane za październik nie przechodzą pod listopad."""
    from eliczydlo.gui.screens.wspolnicy_spolki import EkranWspolnicySpolki

    cfg, watek = watek_gotowy
    ekran = EkranWspolnicySpolki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran.ustaw_okres("2026-10")
    ekran._skladki_spoleczne.setText("1234,56")
    ekran._skladki_zdrowotna.setText("300,00")

    ekran.ustaw_okres("2026-11")

    assert ekran._skladki_spoleczne.text() == ""
    assert ekran._skladki_zdrowotna.text() == ""


def test_podatki_nowy_miesiac_zrzuca_tabele_platnosci(qtbot, pomost_zadan, watek_gotowy):
    from eliczydlo.gui.screens.podatki import EkranPodatki

    cfg, watek = watek_gotowy
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran.ustaw_okres("2026-10")
    ekran._tabela_platnosci.setRowCount(2)

    ekran.ustaw_okres("2026-11")

    assert ekran._tabela_platnosci.rowCount() == 0
