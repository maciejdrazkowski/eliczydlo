"""Panel „Korekty odliczenia VAT” na ekranie VAT i JPK.

Prawdziwy `WatekBazy` i prawdziwe usługi. Przycisk pojazdu zakłada ten sam wiersz co CLI
`korekty-vat pojazd`, a odmowa usługi (zły numer faktury) nie zapisuje nic i nie wysyła zlecenia.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.dialogi_korekty_vat import PanelKorektVat
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _podmiot(tmp_path: Path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("korekty VAT: okno"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="jdg",
    )
    return core_config.wczytaj(sciezka_config=wynik.plik_config), wynik.sciezka_bazy


def _watek(qtbot, cfg, sciezka_bazy: Path, pomost_zadan, zamknij_watek) -> WatekBazy:
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return watek


def test_pojazd_z_panelu_zaklada_ten_sam_wiersz_co_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        faktura = _dodaj_fakture_zakupu(
            conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04"
        )
    finally:
        conn.close()
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._pojazd_faktura.setText(str(faktura))
    panel._pojazd_udzial.setCurrentIndex(panel._pojazd_udzial.findData(50))
    panel._przycisk_pojazd.click()
    qtbot.waitUntil(lambda: panel._wynik.text().startswith("Pojazd zapisany"), timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT udzial FROM rejestr_vat_pojazd WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()
    finally:
        conn.close()
    assert wiersz is not None and str(wiersz[0]) == "0.5"


def test_numer_z_litera_nie_wysyla_zlecenia_i_mowi_co_poprawic(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._ulga_faktura.setText("12a")
    panel._przycisk_ulga.click()

    assert panel._wynik.text() == "Numer faktury sprzedaży: podaj numer z listy faktur."
    assert panel._przycisk_ulga.isEnabled()


def test_proporcja_z_panelu_pokazuje_zdania_z_uslugi(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Bez obrotu w 2026 proporcja jest szacunkowa (ust. 8): panel pokazuje zdanie z usługi,
    # tak samo jak CLI `korekty-vat proporcja` i strona.
    cfg, sciezka_bazy = _podmiot(tmp_path)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKorektVat(cfg, watek)
    qtbot.addWidget(panel)

    panel._rok_proporcji.setValue(2027)
    panel._przycisk_proporcja.click()

    qtbot.waitUntil(lambda: "Proporcja za 2027: szacunkowa (art. 90 ust. 8)" in panel._wynik.text(), timeout=5000)
    assert panel._przycisk_proporcja.isEnabled()
