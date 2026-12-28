"""Okno Profile podatkowe: „Podstawa zaliczek uproszczonych…”, „Przychód małego podatnika…” i ich odczyty.

Kurs euro i zerowa sprzedaż VAT są na ekranie VAT i JPK (testy w `test_gui_vat_jpk.py`). Przyciski tutaj idą przez
wątek bazy (`WatekBazy`), który woła adapter z `cfg` pierwszym argumentem, tak jak kolejka i worker. Dowód to wiersz
w bazie po kliknięciu, a nie stan przycisku.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens import profile_podatkowe as ekran_modul
from eliczydlo.gui.screens.profile_podatkowe import EkranProfilePodatkowe
from tests.test_gui_faktury_zakup import _z_dysku, watek_gotowy  # noqa: F401


def _ekran(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DANE, timeout=5000):
        ekran = EkranProfilePodatkowe(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran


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


def test_okno_zapisuje_przychod_malego_przez_watek_z_cfg(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    ekran = _ekran(qtbot, watek_gotowy, pomost_zadan)

    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2025, True))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("5000000,00", True))
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PRZYCHOD, timeout=5000):
        ekran._zapisz_przychod()

    wiersz = _z_dysku(
        tmp_path / "test.db",
        lambda c: c.execute("SELECT rok, kwota FROM maly_podatnik_przychod").fetchone(),
    )
    assert tuple(wiersz) == (2025, "5000000.00")


def test_okno_po_zapisie_przychodu_mowi_to_samo_co_cli(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # Zapis przez okno pokazuje ten sam tekst co `maly-podatnik przychod zapisz`: kwota z przecinkiem i zdanie, że do
    # limitu wchodzi większa z kwot (ewidencja albo wpis).
    ekran = _ekran(qtbot, watek_gotowy, pomost_zadan)
    pokazane: list[str] = []

    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2025, True))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("5000000,00", True))
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: pokazane.append(a[2]))

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PRZYCHOD, timeout=5000):
        ekran._zapisz_przychod()

    assert pokazane == [
        "Zapisano przychód wraz z należnym VAT: 5000000,00 zł (przy zwolnieniu z VAT bez VAT). "
        "Do limitu małego podatnika liczy się większa z kwot: ta i ewidencja."
    ]


def test_okno_pokazuje_zapisana_podstawe_i_brak_podstawy(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    ekran = _ekran(qtbot, watek_gotowy, pomost_zadan)
    pokazane: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: pokazane.append(a[2]))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2027, True))
    odpowiedzi = iter([("120000,00", True), ("", True)])
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODSTAWA, timeout=5000):
        ekran._zapisz_podstawe()

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODSTAWA_ODCZYT, timeout=5000):
        ekran._pokaz_podstawe()
    # Ręcznie: wpisane 120000,00 to zeznanie złożone w 2026 (za 2025), a zeznania złożonego w 2025 (za 2024) brak.
    assert (
        "Podstawa za 2027 r.: dochód z zeznania złożonego w 2026 r. (za 2025 r.) 120000.00 zł; dochód z zeznania złożonego w 2025 r. (za 2024 r.) brak wpisu." in pokazane[-1]
    )

    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2029, True))
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PODSTAWA_ODCZYT, timeout=5000):
        ekran._pokaz_podstawe()
    assert pokazane[-1].startswith("Nie ma wpisanej podstawy za 2029 r.")


def test_okno_pokazuje_przychod_z_wpisu_i_brak_przychodu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # Odczyt przychodu idzie przez wątek tą samą funkcją co CLI `maly-podatnik przychod pokaz` i strona.
    ekran = _ekran(qtbot, watek_gotowy, pomost_zadan)
    pokazane: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: pokazane.append(a[2]))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2025, True))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("5000000,00", True))
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PRZYCHOD, timeout=5000):
        ekran._zapisz_przychod()

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PRZYCHOD_ODCZYT, timeout=5000):
        ekran._pokaz_przychod()
    assert "5000000,00 zł, pochodzi z wpisu ręcznego" in pokazane[-1]

    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (2028, True))
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PRZYCHOD_ODCZYT, timeout=5000):
        ekran._pokaz_przychod()
    assert pokazane[-1].startswith("Nie ma przychodu za 2028 r.")
