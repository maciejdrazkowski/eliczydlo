"""Okno „Raport kasy (RO)" na ekranie Faktury sprzedaży. Test klika przycisk ekranu i wypełnia
prawdziwy dialog (mockowany jest wyłącznie `.exec`, pętla modalna zawiesiłaby bieg). Asercje
czytają bazę świeżym połączeniem i treść przechwyconego komunikatu: raport 1230,00 zł brutto
przy stawce 23 % to netto 1000,00 zł (1230 × 100 / 123) i VAT 230,00 zł (K_19 i K_20)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import FakturyError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_modul
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from tests.conftest import oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config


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
    dialog._data.setText("2026-12-10")
    dialog._brutto.setText("1230,00")
    dialog._stawka.setCurrentIndex(dialog._stawka.findData("23"))


def _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch):
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        "faktury_sprzedazy_lista",
        "faktury_sprzedazy_otwarte_proby_ksef",
        timeout=5000,
    ):
        ekran.odswiez()

    otwarte: list[dialogi_ksef_modul.RaportKasyDialog] = []

    def _exec(self) -> QDialog.DialogCode:
        otwarte.append(self)
        _wypelnij_dialog(self)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.RaportKasyDialog, "exec", _exec)
    return ekran, otwarte


def test_okno_raportu_kasy_oferuje_stawki_0_procent_i_zw(qtbot):
    """Lista stawek okna ma 0 % (K_13) i zw (K_10); zw bez znaku % (uwaga recenzji C231)."""
    dialog = dialogi_ksef_modul.RaportKasyDialog()
    qtbot.addWidget(dialog)

    etykiety = [dialog._stawka.itemText(i) for i in range(dialog._stawka.count())]
    assert "0%" in etykiety
    assert "zw" in etykiety
    assert dialog._stawka.findData("0") != -1
    assert dialog._stawka.findData("zw") != -1


def test_raport_kasy_z_okna_zapisuje_ro_k19_k20_i_pokazuje_numer(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran, otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch)

    assert ekran._przycisk_raport_kasy.isEnabled()
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_RAPORT_KASY,
    ):
        ekran._przycisk_raport_kasy.click()

    assert len(otwarte) == 1, "przycisk ma otworzyć dokładnie jeden dialog"
    assert len(zapadka_okien_bledu) == 0
    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    komunikat = zapadka_okien_bledu.statyczne[0].tekst
    assert "RO/2026/0001" in komunikat and "1000.00" in komunikat and "230.00" in komunikat

    stan = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT k_19, k_20 FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = 'RO/2026/0001'"
        ).fetchall(),
    )
    assert [(Decimal(a), Decimal(b)) for a, b in stan] == [(Decimal("1000.00"), Decimal("230.00"))]


def test_raport_kasy_liczy_sie_w_zleceniach_w_locie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zapis raportu idzie jak pozostałe zlecenia: licznik rośnie o jeden przy kliknięciu i wraca do zera
    z wynikiem. Bez tego zaległa odpowiedź innego zlecenia zdjęłaby zajętość przed czasem."""
    cfg, watek, _sciezka_bazy = watek_gotowy
    ekran, otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch)
    assert ekran._zlecenia_w_locie == 0

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_RAPORT_KASY,
    ):
        ekran._przycisk_raport_kasy.click()
        assert ekran._zlecenia_w_locie == 1
        assert ekran._zajety is True

    assert len(otwarte) == 1
    assert ekran._zlecenia_w_locie == 0
    assert ekran._zajety is False


@pytest.mark.parametrize(
    "id_polecenia",
    [
        ekran_modul._POL_RAPORT_KASY,
        ekran_modul._POL_USUN_RAPORT_KASY,
        ekran_modul._POL_SRODOWISKO,
        ekran_modul._POL_ZAPLATA_KASOWA,
    ],
)
def test_odmowa_uslugi_pokazuje_blad_i_odblokowuje_ekran(
    qtbot, watek_gotowy, zapadka_okien_bledu, id_polecenia
):
    """Odmowa usługi dla zlecenia z ekranu trafia do tego ekranu (router), a nie do domyślnego odbiorcy.
    Ekran schodzi z zajętości i przyciski wracają, zamiast zostać z zasłoną do restartu."""
    cfg, watek, _sciezka_bazy = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    ekran._zlecenia_w_locie = 1
    ekran._ustaw_zajety(True)

    watek.router_bledow.obsluz(id_polecenia, FakturyError("odmowa usługi testowa"))

    assert len(zapadka_okien_bledu) == 1
    assert "odmowa usługi testowa" in zapadka_okien_bledu[0].tekst
    assert ekran._zajety is False
    assert ekran._zlecenia_w_locie == 0
    assert ekran._przycisk_raport_kasy.isEnabled()


def test_storno_raportu_kasy_z_okna_pokazuje_komunikat_i_zapisuje_storno(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Storno z okna: numer raportu i dzień storna z dwóch okien tekstowych idą do usługi, a jej wynik
    (napis z numerem storna) ląduje w oknie informacyjnym jako tekst. Raport 1230,00 zł brutto na 23 %
    to netto 1000,00 zł i VAT 230,00 zł; storno z 11.12.2026 to RO/2026/0002 z kwotami ze znakiem minus."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran, _otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_RAPORT_KASY,
    ):
        ekran._przycisk_raport_kasy.click()

    odpowiedzi = iter([("RO/2026/0001", True), ("2026-12-11", True)])
    monkeypatch.setattr(
        ekran_modul.QInputDialog, "getText", staticmethod(lambda *_a, **_k: next(odpowiedzi))
    )
    assert ekran._przycisk_storno_raportu_kasy.isEnabled()
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_STORNO_RAPORT_KASY,
    ):
        ekran._przycisk_storno_raportu_kasy.click()

    komunikat = zapadka_okien_bledu.statyczne[-1]
    assert komunikat.metoda == "information"
    assert komunikat.tekst.startswith("Storno RO/2026/0002 raportu RO/2026/0001 wpisane w okresie 2026-12")
    stan = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT dowod_sprzedazy, k_19, k_20 FROM rejestr_vat_raport_kasy ORDER BY dowod_sprzedazy"
        ).fetchall(),
    )
    assert [(n, Decimal(a), Decimal(b)) for n, a, b in stan] == [
        ("RO/2026/0001", Decimal("1000.00"), Decimal("230.00")),
        ("RO/2026/0002", Decimal("-1000.00"), Decimal("-230.00")),
    ]
