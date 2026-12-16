"""Sekcja „Przekształcenie w spółkę” na ekranie Remanenty (`gui/zakonczenie_dzialalnosci.py`).

Wzorem `test_gui_zakonczenie.py`: ekran przez wątek roboczy, fixtury z `tests.conftest`. Wpis do KRS
w bazie zakłada test przed startem wątku, bo sekcja pokazuje stan z bazy, a nie z configu."""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui import zakonczenie_dzialalnosci as ekran_zakonczenia  # noqa: E402
from eliczydlo.gui.screens.remanenty import EkranRemanenty  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot  # noqa: E402

ROK = 2027
WPIS = date(2027, 7, 1)


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def uruchom_watek(qtbot, pomost_zadan, tmp_path):
    """Wątek bazy ze świeżą bazą; opcjonalnie z wpisem przekształcenia zapisanym przed startem."""
    watki: list[WatekBazy] = []

    def fabryka(*, z_wpisem: bool):
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn_setup = db.polacz(sciezka_bazy)
        db.migruj(conn_setup)
        oznacz_podmiot(conn_setup)
        if z_wpisem:
            conn_setup.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (WPIS.isoformat(),))
            conn_setup.commit()
        conn_setup.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        watki.append(watek)
        return cfg, watek

    yield fabryka
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _ekran(qtbot, cfg, watek) -> EkranRemanenty:
    ekran = EkranRemanenty(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setValue(ROK)
    return ekran


def _czekaj_na_stan(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_PRZ_STAN):
        ekran._przeksztalcenie.odswiez()


def test_bez_wpisu_zapis_jest_dostepny_a_wykaz_i_spis_nie(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg, watek = uruchom_watek(z_wpisem=False)
    ekran = _ekran(qtbot, cfg, watek)

    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    sekcja = ekran._przeksztalcenie
    assert "Brak wpisu przekształcenia" in sekcja._opis.text()
    assert sekcja._przycisk_zapisz.isEnabled()
    assert not sekcja._przycisk_spis.isEnabled()
    assert not sekcja._przycisk_wykaz.isEnabled()


def test_z_wpisem_w_bazie_jdg_odblokowuje_wykaz_i_spis(qtbot, tmp_path, pomost_zadan, uruchom_watek):
    cfg, watek = uruchom_watek(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)

    _czekaj_na_stan(qtbot, pomost_zadan, ekran)

    sekcja = ekran._przeksztalcenie
    assert "2027-07-01" in sekcja._opis.text()
    assert "2027-06-30" in sekcja._opis.text()
    assert not sekcja._przycisk_zapisz.isEnabled()
    assert sekcja._przycisk_spis.isEnabled()
    assert sekcja._przycisk_wykaz.isEnabled()


def test_wykaz_bez_skladnikow_mowi_zdaniem(qtbot, tmp_path, pomost_zadan, uruchom_watek, monkeypatch):
    cfg, watek = uruchom_watek(z_wpisem=True)
    ekran = _ekran(qtbot, cfg, watek)
    _czekaj_na_stan(qtbot, pomost_zadan, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda self, tytul, tekst, *a: komunikaty.append(tekst))

    with pomost_zadan.czekaj_na(qtbot, ekran_zakonczenia._POL_PRZ_WYKAZ):
        ekran._przeksztalcenie._pokaz_wykaz()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Na dzień zakończenia nie ma składników majątku w ewidencji."]
