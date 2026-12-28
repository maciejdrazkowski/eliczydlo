"""Pola odnotowania złożenia DRA KEDU w oknie: data złożenia i identyfikator.

Data złożenia nie jest już dzisiejszą datą wpisaną z góry: program nie zgaduje
(AGENTS.md, reguła 5). Identyfikator i data należą do jednego pliku, więc nie
przechodzą do następnego.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui import dialogi_dra_kedu as dra_modul
from eliczydlo.gui.dialogi_dra_kedu import PanelDraKedu
from eliczydlo.uslugi.zus import PlikDraKedu
from tests.test_gui_faktury_sprzedaz import watek_gotowy  # noqa: F401 — fikstura
from tests.test_gui_pliki_wynikowe_zdalne import _wynik


def _panel(qtbot, monkeypatch, cfg, watek) -> PanelDraKedu:
    monkeypatch.setattr(dra_modul.polecenia, "wydruk_kontrolny_dra_kedu", lambda _w: "")
    panel = PanelDraKedu(cfg, watek)
    qtbot.addWidget(panel)
    return panel


def _pokaz_plik(panel: PanelDraKedu, tmp_path: Path, nazwa: str, okres: str) -> None:
    plik = tmp_path / "biezace" / "2026" / "wyniki" / nazwa
    panel._wynik_gotowy(
        dra_modul._POL_DRA_KEDU, _wynik(PlikDraKedu, okres=okres, sciezka=plik, sha256="ab")
    )


def test_data_zlozenia_zaczyna_pusta_a_nie_dzisiejsza(qtbot, monkeypatch, watek_gotowy):
    """Przed poprawką pole wpisywało `date.today()` przy budowie okna. Okno otwarte kilka dni
    dawało datę złożenia sprzed wysyłki, a „Odnotuj” bez poprawki zapisywało ją w rejestrze."""
    cfg, watek = watek_gotowy
    panel = _panel(qtbot, monkeypatch, cfg, watek)

    assert panel._pole_zlozono.text() == ""


def test_zapisz_plik_czysci_date_i_identyfikator_poprzedniego_pliku(
    qtbot, monkeypatch, watek_gotowy, tmp_path
):
    """Identyfikator wrześniowego złożenia (ID-WRZESIEN) nie może trafić do wpisu za październik.
    `_zapisz_plik` startuje nowy plik, więc czyści oba pola; kontekst wysyłki atrapujemy."""
    cfg, watek = watek_gotowy
    panel = _panel(qtbot, monkeypatch, cfg, watek)
    _pokaz_plik(panel, tmp_path, "DRA-2026-09.xml", "2026-09")
    panel._pole_zlozono.setText("2026-10-03")
    panel._pole_identyfikator.setText("ID-WRZESIEN")
    monkeypatch.setattr(panel._kontekst, "wyslij", lambda *_a, **_k: None)

    panel._zapisz_plik()

    assert panel._pole_identyfikator.text() == ""
    assert panel._pole_zlozono.text() == ""


def test_okres_ekranu_jest_wartoscia_poczatkowa_panelu(qtbot, watek_gotowy):
    """Dialog otwarty z ekranu startuje od miesiąca ekranu, a nie od miesiąca zegara."""
    cfg, watek = watek_gotowy
    panel = PanelDraKedu(cfg, watek, okres="2026-10")
    qtbot.addWidget(panel)

    assert panel._pole_okres.text() == "2026-10"


def test_wyczysc_czysci_identyfikator(qtbot, monkeypatch, watek_gotowy, tmp_path):
    """Po `wyczysc` (zmiana podmiotu) identyfikator z poprzedniej deklaracji nie zostaje w polu."""
    cfg, watek = watek_gotowy
    panel = _panel(qtbot, monkeypatch, cfg, watek)
    _pokaz_plik(panel, tmp_path, "DRA-2026-09.xml", "2026-09")
    panel._pole_identyfikator.setText("ID-WRZESIEN")

    panel.wyczysc()

    assert panel._pole_identyfikator.text() == ""
