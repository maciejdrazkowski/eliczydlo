"""Kurs NBP w kreatorze faktury należy do waluty, z którą został pobrany (C096#5).

Stary kurs EUR po zmianie waluty na USD przeszedłby walidację: domena sprawdza tylko
datę tabeli, a walutę bierze z bieżącego pola. Test trzyma kurs i datę po stronie okna.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from tests.test_gui_vat_ue import watek_gotowy


def _kreator(qtbot, pomost_zadan, cfg, watek) -> KreatorFakturyDialog:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    return dialog


def _odpowiedz_nbp(waluta: str) -> SimpleNamespace:
    """Atrapa `WynikKursu`: kurs 4,2500 z tabeli 171/A/NBP/2026 z dnia 24.08.2026."""
    return SimpleNamespace(
        blad=None,
        waluta=waluta,
        kurs_do_wpisania="4,2500",
        tabela="171/A/NBP/2026",
        data_publikacji=date(2026, 8, 24),
        komunikat="Kurs średni NBP",
    )


def _pola_kursu_vat(dialog) -> tuple[str, str, str]:
    return (dialog._pole_kurs_vat.text(), dialog._pole_tabela_vat.text(), dialog._pole_data_kursu_vat.text())


@pytest.fixture
def okna_kursu(monkeypatch):
    """Zapisuje komunikaty zamiast otwierać modalne okna."""
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(("info", a[2])))
    monkeypatch.setattr(kreator_modul.QMessageBox, "warning", lambda *a, **k: komunikaty.append(("warning", a[2])))
    return komunikaty


def test_zmiana_waluty_kasuje_pobrany_kurs_vat_z_tabela_i_data(qtbot, watek_gotowy, pomost_zadan, okna_kursu):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._pole_waluta.setText("EUR")
    dialog._pokaz_kurs(kreator_modul._POL_KURS_VAT, _odpowiedz_nbp("EUR"))
    assert _pola_kursu_vat(dialog) == ("4,2500", "171/A/NBP/2026", "2026-08-24")

    dialog._pole_waluta.setText("USD")

    assert _pola_kursu_vat(dialog) == ("", "", "")


def test_spozniona_odpowiedz_dla_innej_waluty_nie_wpisuje_kursu(qtbot, watek_gotowy, pomost_zadan, okna_kursu):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek)
    dialog._pole_waluta.setText("USD")

    dialog._pokaz_kurs(kreator_modul._POL_KURS_VAT, _odpowiedz_nbp("EUR"))

    assert _pola_kursu_vat(dialog) == ("", "", "")
    assert okna_kursu and okna_kursu[-1][0] == "warning"
    assert "pobierz kurs ponownie" in okna_kursu[-1][1]
