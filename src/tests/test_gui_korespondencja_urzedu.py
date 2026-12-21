"""Okno „Korespondencja z urzędem”: listy wyboru zaczynają się od pozycji pustej, więc program nie zgaduje
terminu ani podstawy. Prawdziwy dialog, mockowany jest wyłącznie `exec` (pętla modalna zawiesiłaby bieg).
Zapis idzie przez tę samą funkcję co CLI i strona, a asercje czytają wiersz świeżym połączeniem."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox, QDialog

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.screens import korespondencja_urzedu as ekran_modul
from eliczydlo.gui.screens.korespondencja_urzedu import EkranKorespondencjiUrzedu
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, zapytanie: str) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def _zatwierdz_dialog(monkeypatch: pytest.MonkeyPatch, wartosci: dict[str, str]) -> None:
    """Pola ustawia się tak, jak zrobiłby to użytkownik. Pole, którego nie ma w `wartosci`, zostaje
    z wartością domyślną dialogu: to ona jest przedmiotem testu."""

    def _exec(self) -> QDialog.DialogCode:
        for nazwa, wartosc in wartosci.items():
            pole = self._pola[nazwa]
            if isinstance(pole, QComboBox):
                pole.setCurrentIndex(pole.findData(wartosc))
            else:
                pole.setText(wartosc)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_modul._FormularzDialog, "exec", _exec)


def test_pismo_bez_terminu_z_okna_zapisuje_pismo_bez_terminu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    # Lista „Termin do wykonania” zaczyna się od „bez terminu”: nie wybrano nic, więc termin jest pusty.
    _zatwierdz_dialog(monkeypatch, {
        "organ": "Urząd Skarbowy testowy", "znak": "WSO.1", "sposob": "bezposrednio",
        "zdarzenie": "2027-03-10", "termin_liczba": "",
    })

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PISMO,
    ):
        ekran._dodaj_pismo()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(sciezka_bazy, "SELECT termin_rodzaj, termin_liczba FROM pismo_organu") == [(None, None)]


def test_schemat_promotora_z_okna_bez_podstawy_zapisuje_schemat(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKorespondencjiUrzedu(cfg, watek)
    qtbot.addWidget(ekran)
    # Rola domyślna to promotor, a podstawa korzystającego zostaje na pozycji „nie dotyczy”.
    _zatwierdz_dialog(monkeypatch, {"zdarzenie": "2027-03-10"})

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_MDR_SCHEMAT,
    ):
        ekran._dodaj_schemat()

    assert len(zapadka_okien_bledu) == 0
    assert _z_dysku(sciezka_bazy, "SELECT rola, podstawa, data_zdarzenia FROM mdr_informacja") == [
        ("promotor", None, "2027-03-10")
    ]


def test_rodzaj_szczegolne_w_oknie_opisuje_ppd1_jako_osobny_wzor(qtbot):
    # DU/2026/1275 ma osobne druki: PPS-1 (pełnomocnictwo szczególne) i PPD-1 (do doręczeń).
    # Opis rodzaju nie może przypisywać pełnomocnictwa do doręczeń do PPS-1.
    dialog = ekran_modul._FormularzDialog("Pełnomocnictwo", [("rodzaj", "Rodzaj", ekran_modul._RODZAJE, "")])
    qtbot.addWidget(dialog)
    combo = dialog._pola["rodzaj"]
    assert isinstance(combo, QComboBox)
    opis = combo.itemText(combo.findData("szczegolne"))
    assert opis.startswith("pełnomocnictwo szczególne (PPS-1, DU/2026/1275)")
    assert "do doręczeń osobny wzór PPD-1" in opis
