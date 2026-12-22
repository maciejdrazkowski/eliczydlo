"""Okno przemieszczeń i call-off: etykiety punktów z ustawy i dialog zdarzeń wysyłki. Bez PySide6
plik się pomija. Dialog niczego nie wysyła: zbiera napisy dla tej samej funkcji co CLI i strona."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QDialog  # noqa: E402

from eliczydlo.core import config as core_config  # noqa: E402
from eliczydlo.core import db  # noqa: E402
from eliczydlo.gui import dialogi_ksef  # noqa: E402
from eliczydlo.gui.screens import faktury_zakup as ekran_modul  # noqa: E402
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia  # noqa: E402
from eliczydlo.rejestr_vat.przemieszczenia import OPISY_PUNKTOW_WYLACZEN  # noqa: E402
from tests.conftest import oznacz_podmiot  # noqa: E402
from tests.test_jpk_v7m import _zapisz_config  # noqa: E402


def test_punkty_wylaczen_sa_z_tresci_ustawy():
    opisy = dict(OPISY_PUNKTOW_WYLACZEN)

    # Pkt 6 to wycena i prace, nie wymiana; pkt 8 to czasowe u\u017cywanie do 24 miesi\u0119cy z zwolnieniem z cła.
    assert opisy["6"] == "Pkt 6: wycena albo prace na towarze"
    assert "do 24 miesięcy" in opisy["8"]
    assert "zwolnienie z cła" in opisy["8"]
    assert "w celu świadczenia usług" in opisy["7"]


def test_dialog_zdarzenia_wysylki_startuje_bez_wartosci_domyslnych(qtbot):
    dialog = dialogi_ksef.CallOffZdarzenieDialog()
    qtbot.addWidget(dialog)

    assert dialog.parametry() == {"rodzaj": "", "id": "", "data": "", "wartosc": "", "powod": ""}


@pytest.fixture
def watek_z_wysylka(qtbot, tmp_path, pomost_zadan):
    """Baza z jedną wysyłką call-off 15 000 zł (10.01.2027), którą okno ma zamknąć częściowo."""
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wysylka = rv_przemieszczenia.przygotuj_call_off(
        nazwa_nabywcy="Muster GmbH",
        nr_vat_nabywcy="DE987654321",
        nr_vat_wlasny="DE123456789",
        data_wysylki=date(2027, 1, 10),
        data_wprowadzenia=date(2027, 1, 10),
        wartosc=Decimal("15000"),
        adres_magazynu="Lagerstrasse 1, 10115 Berlin",
        opis="pompy hydrauliczne",
        ilosc="120 sztuk",
    )
    rv_przemieszczenia.zapisz_call_off(conn_setup, wysylka)
    conn_setup.commit()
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


def test_zdarzenie_wysylki_z_okna_przekazuje_czesc_wartosci_do_powrotu(
    qtbot, watek_z_wysylka, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_z_wysylka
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

    def _exec(self) -> QDialog.DialogCode:
        # Okno przekazuje część wartości z pola dialogu; bez niej powrót zamknąłby całe 15 000 zł.
        self._rodzaj.setCurrentIndex(self._rodzaj.findData("powrot"))
        self._id.setText("1")
        self._data.setText("2027-08-15")
        self._wartosc.setText("4000,00")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef.CallOffZdarzenieDialog, "exec", _exec)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_CALL_OFF_ZDARZENIE,
    ):
        ekran._przycisk_call_off_zdarzenie.click()

    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    assert _z_dysku(
        sciezka_bazy,
        lambda c: c.execute("SELECT rodzaj, data, wartosc FROM rejestr_vat_call_off_zdarzenie").fetchall(),
    ) == [("powrot", "2027-08-15", "4000.00")]
