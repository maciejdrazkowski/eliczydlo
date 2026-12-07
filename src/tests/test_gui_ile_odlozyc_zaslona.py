"""Ekran „Ile odłożyć": zasłona „Wczytywanie…" schodzi, gdy OBA odczyty
zakończą się, każdy wynikiem albo błędem. Błąd jednego odczytu (odmowa
domeny, np. okres przed rozpoczęciem działalności) nie może zostawić ekranu
pod zasłoną na stałe. Zły okres nie zakłada zasłony wcale: żaden odczyt nie
zostanie wysłany.

MUTACJA: usuń wywołanie `self._zakoncz_odczyt()` z `_blad_wplat`
(`gui/screens/ile_odlozyc.py`). Test czerwienieje: przycisk „Pokaż” zostaje
wyłączony po obu błędach.

Atrapa okna z powłoką i wątek zbudowany-ale-nieuruchomiony: ten sam wzorzec
co `tests/test_gui_wyliczenia_miesiaca_blad_zalegly.py`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.ile_odlozyc import (
    _POL_WPLATY,
    _POL_ZESTAWIENIE,
    EkranIleOdlozyc,
)
from eliczydlo.gui.watek_bazy import WatekBazy

NIP = "1111111111"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek zbudowany, nieuruchomiony: zlecenia zostają w kolejce, a wyniki
    i błędy podaje test wywołaniem metod ekranu."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranIleOdlozyc:
    e = EkranIleOdlozyc(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(e)
    return e


@pytest.fixture
def okna(monkeypatch) -> list[tuple[str, str]]:
    """Wszystko, co ekran mógłby powiedzieć użytkownikowi."""
    zapis: list[tuple[str, str]] = []

    def _statyczne(nazwa):
        def _f(rodzic, tytul, tekst, *a, **k):
            zapis.append((nazwa, f"{tytul}: {tekst}"))
            return QMessageBox.StandardButton.Ok

        return _f

    for nazwa in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, nazwa, staticmethod(_statyczne(nazwa)))
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda self: (
            zapis.append(("exec", f"{self.windowTitle()}: {self.text()}")),
            QMessageBox.StandardButton.Ok,
        )[1],
    )
    return zapis


def test_blad_jednego_odczytu_nie_zostawia_zaslony_po_obu_bledach(ekran, okna):
    """Zasłona trwa, dopóki wraca którykolwiek z dwóch odczytów; po pierwszym
    błędzie błąd jest pokazany, a po drugim (też błędzie) zasłona schodzi."""
    ekran._pole_okres.setText("2026-03")
    ekran._pokaz()
    assert not ekran._przycisk_pokaz.isEnabled()
    assert ekran._zajetosc.tekst() == "Wczytywanie…"
    assert not ekran._zajetosc.isHidden(), "zasłona nie pokazała się przy starcie odczytów"

    ekran._blad_wplat(_POL_WPLATY, RuntimeError("okres przed rozpoczęciem działalności"))
    assert okna, "błąd odczytu wpłat nie został pokazany"
    assert not ekran._przycisk_pokaz.isEnabled(), "zasłona zeszła przed końcem drugiego odczytu"
    assert not ekran._zajetosc.isHidden(), "zasłona zeszła przed końcem drugiego odczytu"

    ekran._blad_zestawienia(_POL_ZESTAWIENIE, RuntimeError("zestawienie nieobliczalne"))
    assert ekran._przycisk_pokaz.isEnabled()
    assert ekran._pole_okres.isEnabled()
    assert ekran._zajetosc.isHidden(), "zasłona nie zeszła po obu błędach"


def test_zly_okres_nie_zaklada_zaslony_i_pokazuje_powod(ekran, okna):
    ekran._pole_okres.setText("2026-3")
    ekran._pokaz()

    assert okna, "zły okres nie został pokazany"
    assert ekran._przycisk_pokaz.isEnabled()
    assert ekran._pole_okres.isEnabled()
    assert ekran._zajetosc.isHidden(), "zły okres założył zasłonę"
