"""Ekran „Podatki i deklaracje > Estoński CIT” w oknie.

Kryteria odbioru:
1. Pozycja i ekran istnieją TYLKO dla ksiąg handlowych (spółka), JDG nie dostaje ekranu.
2. Ekran nie importuje `decimal`: kwoty i stawki przychodzą napisami z `gui.polecenia`.
3. Klik „Zapisz odpowiedzi” woła NAZWANY adapter `zapisz_oswiadczenia_estonski` z tymi odpowiedziami,
   które właściciel zaznaczył (niezaznaczony warunek to „nie”).

MUTACJA-DOWOD: zamiana `odpowiedzi` w `EkranEstonski._zapisz_warunki` na same `True` czerwieni
`test_klik_zapisz_odpowiedzi_woła_adapter_z_zaznaczeniami`; dopisanie `from decimal import Decimal`
do `screens/estonski.py` czerwieni `test_ekran_nie_importuje_decimal`.

Testy GUI są uruchamiane w Actions (lokalny skrypt nie przyjmuje `test_gui_*`).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import ast
import inspect
from pathlib import Path

from eliczydlo.core import config as core_config
from eliczydlo.gui import polecenia
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens import estonski as estonski_modul
from eliczydlo.gui.screens.estonski import EkranEstonski
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy


def test_ekran_nie_importuje_decimal():
    sciezka = Path(inspect.getfile(EkranEstonski))
    drzewo = ast.parse(sciezka.read_text(encoding="utf-8"), filename=str(sciezka))
    naruszenia = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            naruszenia.extend(a.name for a in node.names if a.name.startswith("decimal"))
        elif isinstance(node, ast.ImportFrom) and node.module == "decimal":
            naruszenia.append("decimal")
    assert not naruszenia, f"{sciezka} importuje decimal: {naruszenia}"


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=2027, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def _etykiety(okno: OknoGlowne) -> list[str]:
    return [okno._nawigacja.item(i).text() for i in range(okno._nawigacja.count())]


def test_pozycja_i_ekran_tylko_dla_spolki(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.jdg)
    try:
        assert okno._ekran_estonski is None
        assert "Estoński CIT" not in _etykiety(okno)
    finally:
        watek.zatrzymaj()
        watek.wait()

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        assert isinstance(okno._ekran_estonski, EkranEstonski)
        assert "Estoński CIT" in _etykiety(okno)
        okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu["estonski"])
        assert isinstance(okno._stos_ekranow.currentWidget(), EkranEstonski)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_klik_zapisz_odpowiedzi_woła_adapter_z_zaznaczeniami(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, okres_od, odpowiedzi):
            wolania.append({"okres_od": okres_od, "odpowiedzi": dict(odpowiedzi)})

        monkeypatch.setattr(polecenia, "zapisz_oswiadczenia_estonski", _spy_adapter)

        ekran._od_warunki.setText("2027-01-01")
        ekran._warunki["brak_sprawozdan_msr"].setChecked(True)
        ekran._warunki["brak_wylaczen_art_28k"].setChecked(True)

        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_WARUNKI, timeout=10000):
            ekran._przycisk_warunki.click()

        assert len(wolania) == 1
        assert wolania[0]["okres_od"].isoformat() == "2027-01-01"
        odpowiedzi = wolania[0]["odpowiedzi"]
        assert odpowiedzi["brak_sprawozdan_msr"] is True
        assert odpowiedzi["brak_wylaczen_art_28k"] is True
        assert odpowiedzi["zatrudnienie_lub_wydatki"] is False
    finally:
        watek.zatrzymaj()
        watek.wait()
