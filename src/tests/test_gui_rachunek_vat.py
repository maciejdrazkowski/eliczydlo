"""Okno: rachunek VAT (przycisk „Rachunek VAT…” na Skrzynce pracy).

Dialog wywołuje te same funkcje co CLI `podatki rachunek-vat` i strona (`klienci.polecenia`).
Testy sprawdzają wiersze w bazie i tabelę okna, a nie tylko stan kontrolek.

Liczby z przepisu: wniosek z 15.01.2027 ma termin postanowienia 16.03.2027 (60 dni, art. 108b ust. 3).
"""

from __future__ import annotations

import inspect
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_rachunek_vat import (
    DialogObnizenie,
    DialogPostanowienie,
    DialogRachunekVat,
    DialogWniosekRachunekVat,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import oznacz_podmiot

_RACHUNEK_VAT = "PL61109010140000071219812874"
_RACHUNEK_ROZLICZENIOWY = "PL27114020040000300201355387"


def _cfg(tmp_path: Path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1990, 1, 1)},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {"kod_urzedu_skarbowego": "0202"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _watek(qtbot, tmp_path: Path, pomost_zadan) -> tuple[Konfiguracja, WatekBazy]:
    cfg = _cfg(tmp_path)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _zapytaj(cfg: Konfiguracja, sql: str) -> list[tuple[object, ...]]:
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return [tuple(w) for w in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def test_dialog_wniosku_oddaje_pola_pod_nazwami_adaptera_bez_wartosci_domyslnych(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_wniosek_rachunek_vat).parameters) - {"cfg", "conn", "kontekst"}
    dialog = DialogWniosekRachunekVat()
    qtbot.addWidget(dialog)

    assert set(dialog.wartosci()) == parametry
    assert set(dialog.wartosci().values()) == {""}


def test_dialog_postanowienia_bez_wyniku_nie_ma_wartosci_domyslnej(qtbot):
    dialog = DialogPostanowienie("Wniosek nr 1")
    qtbot.addWidget(dialog)

    assert dialog.wartosci() == {"data_postanowienia": "", "wynik": "", "kwota_przekazana": None}


def test_dialog_zaplaty_oddaje_pola_pod_nazwami_adaptera(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_obnizenie_zobowiazania_vat).parameters) - {
        "cfg",
        "conn",
        "kontekst",
    }
    dialog = DialogObnizenie()
    qtbot.addWidget(dialog)

    assert set(dialog.wartosci()) == parametry


def test_wniosek_z_okna_zapisuje_wiersz_i_pokazuje_termin_postanowienia(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)

    def exec_(self: DialogWniosekRachunekVat) -> QDialog.DialogCode:
        self._rachunek_vat.setText(_RACHUNEK_VAT)
        self._na_rachunek.setText(_RACHUNEK_ROZLICZENIOWY)
        self._kwota.setText("5000")
        self._data_zlozenia.setText("2027-01-15")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogWniosekRachunekVat, "exec", exec_)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "rachunek_vat_wniosek_dodaj",
    ):
        okno._przycisk_wniosek.click()
    qtbot.waitUntil(lambda: okno._wnioski.rowCount() == 1, timeout=10000)

    assert _zapytaj(cfg, "SELECT data_zlozenia, CAST(kwota AS REAL) FROM wniosek_rachunek_vat") == [
        ("2027-01-15", 5000.0)
    ]
    # 15.01.2027 + 60 dni = 16.03.2027 (art. 108b ust. 3 ustawy o VAT).
    assert okno._wnioski.item(0, 5).text() == "2027-03-16"
    assert okno._wnioski.item(0, 6).text() == "bez postanowienia"
    assert okno._przycisk_postanowienie.isEnabled() is False

    okno._wnioski.setCurrentCell(0, 0)
    assert okno._przycisk_postanowienie.isEnabled() is True


def test_postanowienie_z_okna_zamyka_wniosek_w_tabeli(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)

    def exec_wniosek(self: DialogWniosekRachunekVat) -> QDialog.DialogCode:
        self._rachunek_vat.setText(_RACHUNEK_VAT)
        self._na_rachunek.setText(_RACHUNEK_ROZLICZENIOWY)
        self._kwota.setText("5000")
        self._data_zlozenia.setText("2027-01-15")
        return QDialog.DialogCode.Accepted

    def exec_postanowienie(self: DialogPostanowienie) -> QDialog.DialogCode:
        self._data.setText("2027-03-01")
        self._wynik.setCurrentIndex(self._wynik.findData("zgoda"))
        self._kwota.setText("4000")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogWniosekRachunekVat, "exec", exec_wniosek)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_wniosek_dodaj"
    ):
        okno._przycisk_wniosek.click()
    qtbot.waitUntil(lambda: okno._wnioski.rowCount() == 1, timeout=10000)

    okno._wnioski.setCurrentCell(0, 0)
    monkeypatch.setattr(DialogPostanowienie, "exec", exec_postanowienie)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_postanowienie"
    ):
        okno._przycisk_postanowienie.click()
    qtbot.waitUntil(lambda: okno._wnioski.item(0, 6).text() == "zgoda", timeout=10000)

    assert okno._wnioski.item(0, 7).text() == "4000"
    assert _zapytaj(cfg, "SELECT wynik FROM wniosek_rachunek_vat") == [("zgoda",)]


def test_usuniecie_wpisu_obnizenia_z_okna_usuwa_go_z_bazy(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Błędny wpis obniżenia (Z wpisane 100000 zamiast 10000) da się usunąć z okna: przycisk działa na
    zaznaczonym wierszu, po potwierdzeniu woła tę samą usługę co CLI i wpis znika z bazy."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)

    def exec_dodaj(self: DialogObnizenie) -> QDialog.DialogCode:
        self._okres.setText("2027-01")
        self._zobowiazanie.setText("100000")
        self._data_zaplaty.setText("2027-02-15")
        self._stopa.setText("5,75")
        self._zrodlo.setText("komunikat NBP z dnia wpisu")
        self._w_calosci.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogObnizenie, "exec", exec_dodaj)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_obnizenie_dodaj"
    ):
        okno._przycisk_obnizenie.click()
    qtbot.waitUntil(lambda: okno._obnizenia.rowCount() == 1, timeout=10000)
    assert okno._przycisk_usun_obnizenie.isEnabled() is False

    okno._obnizenia.setCurrentCell(0, 0)
    assert okno._przycisk_usun_obnizenie.isEnabled() is True

    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_obnizenie_usun"
    ):
        okno._przycisk_usun_obnizenie.click()
    qtbot.waitUntil(lambda: okno._obnizenia.rowCount() == 0, timeout=10000)

    assert _zapytaj(cfg, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(0,)]
