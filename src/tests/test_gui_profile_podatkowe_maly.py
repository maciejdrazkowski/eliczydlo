"""Okno Profile podatkowe: „Kurs euro małego podatnika…” i „Podstawa zaliczek uproszczonych…”.

Oba przyciski idą przez wątek bazy (`WatekBazy`), który woła adapter z `cfg` pierwszym argumentem,
tak jak kolejka i worker. Dowód to wiersz w bazie po kliknięciu, a nie stan przycisku. Kurs NBP
podmienia atrapa, bo test nie ma sieci.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens import profile_podatkowe as ekran_modul
from eliczydlo.gui.screens.profile_podatkowe import EkranProfilePodatkowe
from eliczydlo.kursy import nbp
from eliczydlo.kursy.nbp import WynikKursu
from tests.test_gui_faktury_zakup import _z_dysku, watek_gotowy  # noqa: F401


def _ekran(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DANE, timeout=5000):
        ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran


def test_okno_potwierdza_kurs_przez_watek_z_cfg(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    ekran = _ekran(qtbot, watek_gotowy, pomost_zadan)

    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2027, True))
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        ),
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KURS, timeout=5000):
        ekran._potwierdz_kurs()

    wiersz = _z_dysku(
        tmp_path / "test.db",
        lambda c: c.execute("SELECT rok, kurs, tabela FROM maly_podatnik_kurs WHERE rok = 2027").fetchone(),
    )
    assert tuple(wiersz) == (2027, "4.3770", "193/A/NBP/2026")


def test_okno_zapisuje_podstawe_zaliczek_przez_watek_z_cfg(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    ekran = _ekran(qtbot, watek_gotowy, pomost_zadan)

    odpowiedzi = iter([("120000,00", True), ("", True)])
    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2027, True))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODSTAWA, timeout=5000):
        ekran._zapisz_podstawe()

    wiersz = _z_dysku(
        tmp_path / "test.db",
        lambda c: c.execute(
            "SELECT rok_podatkowy, dochod_r1, dochod_r2 FROM zaliczka_uproszczona_podstawa"
        ).fetchone(),
    )
    assert tuple(wiersz) == (2027, "120000.00", None)
