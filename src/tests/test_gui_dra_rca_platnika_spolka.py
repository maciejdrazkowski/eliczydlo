"""Ekran „Płace > DRA i RCA płatnika” w oknie dla spółki z o.o. (tor obu ksiąg).

Spółka nie ma ekranu Podatki (tor KPiR), więc składanie DRA i RCA płatnika jest na ekranie Płace.
Prawdziwy `WatekBazy` i prawdziwe usługi. Jedna pracownica (Anna, 6000 zł, lista za listopad) bez
właściciela: IV.37 1898,40, VI.07 465,97, VII.03 153,00, IX.02 2517,37 (suma składek Anny z
`test_zus_kedu_platnika.py`, dopisana tam do JDG-owej 4876,67)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
from pathlib import Path

from eliczydlo.core import db
from eliczydlo.gui.screens.dra_rca_platnika import EkranDraRcaPlatnika
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_gui_dra_rca_platnika import OKRES, PLIK, _wymog_i_plik
from tests.test_zus_kedu_platnika import _anna_zatwierdzona, _cfg


def _ekran(qtbot, tmp_path: Path, pomost_zadan, *, z_osobami: bool):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    if z_osobami:
        _anna_zatwierdzona(cfg, conn, kontekst_testowy("DRA i RCA spółki: lista płac"))
    conn.commit()
    conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranDraRcaPlatnika(cfg, watek)
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def test_spolka_z_osoba_zglozona_widzi_wymog_i_dostaje_plik_z_sumami(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan, z_osobami=True)
    zamknij_watek.append(watek)
    panel = ekran.panel
    assert panel._wydruk.isHidden() and not panel._przycisk_odnotuj.isEnabled()

    _wymog_i_plik(qtbot, panel)

    assert "jest wymagana" in panel._wymog.text()
    plik = cfg.sciezka("biezace") / "2026" / "zus" / PLIK
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel._sha256.text() == f"SHA-256: {sha}"
    wydruk = panel._wydruk.toPlainText()
    assert "Składki społeczne (IV.37): 1898.40 zł" in wydruk
    assert "Składka zdrowotna (VI.07): 465.97 zł" in wydruk
    # Spółka nie ma składki zdrowotnej właściciela w DRA, więc kwota do wpłaty jest równa IX.02 bez dopisku.
    assert "IX.02 w pliku KEDU: 2517.37 zł" in wydruk
    assert "Do zapłaty z DRA: 2517.37 zł" in wydruk
    assert "bez składki zdrowotnej właściciela" not in wydruk
    assert panel._przycisk_odnotuj.isEnabled()


def test_spolka_bez_osob_wymog_mowi_nie_jest_wymagana_i_nie_daje_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg_, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan, z_osobami=False)
    zamknij_watek.append(watek)
    panel = ekran.panel
    panel._pole_okres.setText(OKRES)

    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: "nie jest wymagana" in panel._wymog.text(), timeout=10000)

    assert "brak osób zgłoszonych" in panel._wymog.text()
    assert not panel._przycisk.isEnabled()
    assert panel.ostatni_plik is None
