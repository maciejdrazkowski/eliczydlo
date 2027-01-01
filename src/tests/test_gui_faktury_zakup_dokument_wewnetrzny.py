"""Okno „Dokument wewnętrzny (VAT)" na ekranie Faktury zakupu (art. 7 ust. 2 i art. 8 ust. 2
ustawy o VAT). Test klika przycisk ekranu i wypełnia prawdziwy dialog (mockowany jest
wyłącznie `.exec`, pętla modalna zawiesiłaby bieg). Asercje czytają bazę świeżym połączeniem
i treść przechwyconego `QMessageBox`: 500,00 zł przekazane z prawem do odliczenia to
K_19 500,00 i K_20 115,00 (stawka 23%)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import QDialog

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from tests.stare_fikstury import oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config

_POL_WEWNETRZNY = "faktury_zakupu_dokument_wewnetrzny"


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, odczyt):
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _wypelnij_dialog(dialog) -> None:
    dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData("przekazanie"))
    dialog._data.setText("2026-12-10")
    dialog._odbiorca.setText("Anna Nowak")
    dialog._wartosc.setText("500,00")
    dialog._stawka.setCurrentIndex(dialog._stawka.findData("23"))
    dialog._odliczenie.setCurrentIndex(dialog._odliczenie.findData("tak"))


def _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch):
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()

    otwarte: list[dialogi_ksef_modul.DokumentWewnetrznyDialog] = []

    def _exec(self) -> QDialog.DialogCode:
        otwarte.append(self)
        _wypelnij_dialog(self)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.DokumentWewnetrznyDialog, "exec", _exec)
    return ekran, otwarte


def test_dokument_wewnetrzny_z_okna_zapisuje_k19_k20_i_pokazuje_numer(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran, otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch)

    assert ekran._przycisk_wewnetrzny.isEnabled()
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_WEWNETRZNY,
    ):
        ekran._przycisk_wewnetrzny.click()

    assert len(otwarte) == 1, "przycisk ma otworzyć dokładnie jeden dialog"
    assert len(zapadka_okien_bledu) == 0
    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    komunikat = zapadka_okien_bledu.statyczne[0].tekst
    assert "WEW/2026/0001" in komunikat and "115.00" in komunikat

    stan = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT k_19, k_20 FROM rejestr_vat_wewnetrzny WHERE dowod_sprzedazy = 'WEW/2026/0001'"
        ).fetchall(),
    )
    assert [(Decimal(a), Decimal(b)) for a, b in stan] == [(Decimal("500.00"), Decimal("115.00"))]
