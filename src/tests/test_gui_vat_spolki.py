"""Panel „Kartoteka statusu VAT spółki” na ekranie VAT i JPK (tor ksiąg handlowych).

Prawdziwy `WatekBazy` i prawdziwe usługi. Panel tylko pokazuje wynik usługi: zapis z panelu
zakłada ten sam wiersz co CLI `vat-spolki ustal`, a brak kartoteki pokazuje zdanie z usługi.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.dialogi_vat_spolki import PanelKartotekiVatSpolki
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import inicjacja
from PySide6.QtWidgets import QWidget
from tests.conftest import NIP_TESTOWY, kontekst_testowy, uzupelnij_braki_konfiguracji


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _podmiot(tmp_path: Path, forma_prawna: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("kartoteka statusu VAT: okno"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna=forma_prawna,
    )
    # Nowa firma ma `[dzialalnosc] status_vat = ""` (DO UZUPEŁNIENIA). Odczyt przed uzupełnieniem
    # odmawia, więc test podaje status, jak właściciel po przyjęciu VAT-R.
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    return core_config.wczytaj(sciezka_config=wynik.plik_config), wynik.sciezka_bazy


def _watek(qtbot, cfg, sciezka_bazy: Path, pomost_zadan, zamknij_watek) -> WatekBazy:
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return watek


def _stan() -> StanAplikacji:
    return StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")


def test_spolka_bez_kartoteki_pokazuje_status_z_configu_z_uslugi(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    ekran = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    panel = ekran._panel_vat_spolki

    qtbot.waitUntil(lambda: "więc obowiązuje status z config.toml" in panel._zrodlo.text(), timeout=5000)

    assert not panel.isHidden()
    assert panel._zrodlo.text() == (
        "Status VAT na dziś: niezarejestrowany. Kartoteki statusu VAT spółki na dziś nie ma, "
        "więc obowiązuje status z config.toml ([dzialalnosc] status_vat)."
    )
    assert panel._tabela.rowCount() == 0


def test_zapis_z_panelu_zaklada_ten_sam_wiersz_co_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKartotekiVatSpolki(cfg, watek)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel._zrodlo.text() != "", timeout=5000)

    panel._pole_od.setText("2027-03-01")
    panel._wybor.setCurrentIndex(panel._wybor.findData("czynny"))
    panel._pole_podstawa.setText("VAT-R przyjęty 20.02.2027")
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._tabela.rowCount() == 1, timeout=5000)

    assert panel._tabela.item(0, 0).text() == "2027-03-01"
    assert panel._tabela.item(0, 1).text() == "nadal"
    assert panel._tabela.item(0, 2).text() == "czynny"
    assert panel._wynik.text() == "Zapisano kartotekę statusu VAT spółki nr 1."
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        dane = polecenia.pobierz_kartoteke_vat_spolki(
            cfg, conn, kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test"),
            dzisiaj=date(2027, 3, 10),
        )
    finally:
        conn.close()
    assert dane.wiersze == (("2027-03-01", "nadal", "czynny"),)
    assert dane.zrodlo == "Status VAT na dziś: czynny. Źródło: kartoteka statusu VAT spółki."


def test_jdg_nie_pokazuje_panelu_i_nie_czyta_kartoteki(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    cfg, sciezka_bazy = _podmiot(tmp_path, "jdg")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    # Konstruktor sam woła `odswiez()`, więc szpieg stoi PRZED konstrukcją panelu.
    zlecenia = []
    monkeypatch.setattr(watek, "wykonaj", lambda id_zadania, polecenie, *a, **k: zlecenia.append(id_zadania))
    # Panel w pokazanym rodzicu: bez rodzica `isVisible()` byłoby fałszem niezależnie od flagi.
    okno = QWidget()
    qtbot.addWidget(okno)
    panel = PanelKartotekiVatSpolki(cfg, watek, okno)
    okno.show()

    assert zlecenia == []
    assert not panel.isVisible()
    assert panel.isHidden()
    assert panel._zrodlo.text() == ""
    assert panel._tabela.rowCount() == 0
