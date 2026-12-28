"""Rok serii nowej faktury to rok daty wystawienia, nie rok nagłówka okna.

Przed poprawką kreator dostawał rok z miesiąca nagłówka: w styczniu 2027 nagłówek stoi na grudniu 2026,
więc numer szedł do serii 2026, a data wystawienia (dziś, 2027) odmawiała zapisu. Szkic do wznowienia
szukany był też w złym roku.
"""

from __future__ import annotations


import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate  # noqa: E402

from eliczydlo.gui import kreator_faktury as kreator_modul  # noqa: E402
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from tests.test_gui_vat_ue import watek_gotowy  # noqa: F401,E402


def _kreator(qtbot, pomost_zadan, cfg, watek) -> KreatorFakturyDialog:
    stan = StanAplikacji(srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan)
        qtbot.addWidget(dialog)
    return dialog


def test_rok_serii_idzie_z_daty_wystawienia_nie_z_roku_podanego(qtbot, pomost_zadan, watek_gotowy):
    """Data wystawienia w 2027 daje serię 2027. Kreator nie dostaje roku z nagłówka, więc nic więcej nie ustala."""
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._data_wystawienia.setDate(QDate(2027, 1, 5))

    assert dialog._rok_serii() == 2027


def test_zmiana_daty_na_inny_rok_szuka_szkicu_w_roku_nowej_daty(qtbot, pomost_zadan, watek_gotowy, monkeypatch):
    """Po zmianie daty na 2027 zapytanie o szkic idzie z rokiem 2027, nie z rokiem dialogu."""
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    wyslane: list[int] = []
    monkeypatch.setattr(dialog, "_szukaj_szkicu", lambda: wyslane.append(dialog._rok_serii()))

    # Zmiana daty sama zleca szukanie (sygnał pola); ręczne wywołanie handlera dublowałoby zapytanie.
    dialog._data_wystawienia.setDate(QDate(2027, 1, 5))

    assert wyslane == [2027]


def test_tytul_okna_nie_niesie_roku_z_naglowka(qtbot, pomost_zadan, watek_gotowy):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)

    assert "2026" not in dialog.windowTitle()
