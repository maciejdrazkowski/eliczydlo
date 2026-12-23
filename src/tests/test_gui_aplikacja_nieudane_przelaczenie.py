"""`aplikacja._wystartuj`: co pokazuje sygna\u0142 `przelaczenie_nieudane`.

Dwa stany pod jednym sygna\u0142em. Odmowa PRZED rozbi\u00f3rk\u0105 zostawia stare okno
(komunikat na nim). Awaria startu drugiej bazy przychodzi PO rozbi\u00f3rce, gdy okna
ju\u017c nie ma, i ma pokaza\u0107 ekran awaryjny, nawet gdy jest to `OknoError` (zdalny
wątek zg\u0142asza tak samo odmow\u0119 i awari\u0119 startu). Rozr\u00f3\u017cnienie idzie po stanie
okna, nie po typie wyj\u0105tku."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QObject, Signal

from eliczydlo.bledy import OknoError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import aplikacja


class _AtrapaWatku(QObject):
    """Wątek bez bazy: `_wystartuj` tylko podłącza sygnały i woła `start`."""

    gotowy = Signal()
    blad_startu = Signal(object)

    def start(self) -> None:
        pass


@pytest.fixture
def przelacznik(monkeypatch, tmp_path):
    monkeypatch.setattr(aplikacja, "utworz_watek", lambda cfg, *a, **k: _AtrapaWatku())
    uchwyty: dict[str, object] = {}
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    aplikacja._wystartuj(cfg, None, uchwyty)
    return uchwyty["przelacznik"]


@pytest.fixture
def zapisy(monkeypatch):
    wywolania: dict[str, list] = {"domenowe": [], "awaryjne": []}
    monkeypatch.setattr(
        aplikacja, "pokaz_blad_domenowy", lambda okno, wyjatek: wywolania["domenowe"].append((okno, wyjatek))
    )
    monkeypatch.setattr(
        aplikacja,
        "_pokaz_ekran_awaryjny",
        lambda wyjatek, sciezka_log, uchwyty, sciezka_config=None: wywolania["awaryjne"].append(
            (wyjatek, sciezka_config)
        ),
    )
    return wywolania


def test_odmowa_przed_rozbiorka_pokazuje_komunikat_na_starym_oknie(przelacznik, zapisy):
    stare_okno = object()
    przelacznik._okno = stare_okno  # okno stoi: rozbiórki jeszcze nie było
    odmowa = OknoError("PRZELACZENIE ODMOWIONE", kod="okno.przelaczenie")

    przelacznik.przelaczenie_nieudane.emit(odmowa)

    assert zapisy["domenowe"] == [(stare_okno, odmowa)]
    assert zapisy["awaryjne"] == []


def test_awaria_startu_po_rozbiorce_pokazuje_ekran_awaryjny_nawet_dla_oknoerror(przelacznik, zapisy):
    """Okno rozebrane (`_okno` = None), drugi wątek nie wystartował: `OknoError`
    z zapisanej kopii to awaria, nie odmowa. Komunikat na nieistniejącym oknie
    dałby to, co zgłasza recenzja: ekran awaryjny się nie pokazuje."""
    przelacznik._okno = None
    awaria = OknoError("Nie ma po\u0142\u0105czenia i nie ma zapisanej kopii", kod="okno.start_zdalny")

    przelacznik.przelaczenie_nieudane.emit(awaria)

    assert zapisy["domenowe"] == []
    assert zapisy["awaryjne"] == [(awaria, przelacznik.cfg.plik_config)]
