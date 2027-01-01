"""Okno KPiR: ręczny przychód bez faktury przez prawdziwy `WatekBazy`.

Dowody skutkiem, nie napisem: wiersz w `kpir_wpis` z numerem dowodu w kolumnie 4,
wpis `ksiegowanie_przychodu` w dzienniku zdarzeń i plik `kpir-{rok}.csv` na dysku.
Dialog startuje z pustymi polami (żadnych wartości domyślnych) i nie zatwierdza
niepełnych danych.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test okna KPiR wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui.kontekst_powloki import KontekstPowloki  # noqa: E402
from eliczydlo.gui.okno_glowne import OknoGlowne  # noqa: E402
from eliczydlo.gui.screens import ksiega as ekran_modul  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.kpir import model as kpir_model  # noqa: E402
from tests.stare_fikstury import NIP_TESTOWY  # noqa: E402

ROK = 2026
DANE_PRZYCHODU = {
    "data_zdarzenia": date(ROK, 10, 14),
    "nip_kontrahenta": "1111111111",
    "opis": "Sprzedaż bez faktury",
    "kwota": "1234,56",
    "nr_dowodu": "PAR/2026/7",
    "potwierdzono_9a": False,
}


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        },
    )


@pytest.fixture(autouse=True)
def _bez_okien_komunikatow(monkeypatch):
    """Komunikaty są modalne; test sprawdza skutek, nie okno pod nimi."""
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))


@pytest.fixture
def watek_kpir(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    yield SimpleNamespace(cfg=cfg, watek=watek, sciezka_bazy=sciezka_bazy)
    watek.zatrzymaj()
    watek.wait(30000)


def _wiersze_przychodu(sciezka_bazy):
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute(
            "SELECT kol4_nr_dowodu, kol11_razem_przychod FROM kpir_wpis WHERE rok = ? AND kol8_opis = ?",
            (ROK, DANE_PRZYCHODU["opis"]),
        ).fetchall()
    finally:
        conn.close()


def _liczba_dziennika(sciezka_bazy) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        return int(
            conn.execute(
                "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_przychodu'"
            ).fetchone()[0]
        )
    finally:
        conn.close()


def _wypelnij_i_zatwierdz(self: ekran_modul._PrzychodDialog) -> QDialog.DialogCode:
    """Zastępuje `exec`: wpisuje pola tak jak użytkownik, a `wartosci()` czyta je prawdziwie, bez podmiany."""
    self._data.setText(DANE_PRZYCHODU["data_zdarzenia"].isoformat())
    self._nip.setText(DANE_PRZYCHODU["nip_kontrahenta"])
    self._opis.setText(DANE_PRZYCHODU["opis"])
    self._kwota.setText(DANE_PRZYCHODU["kwota"])
    self._dowod.setText(DANE_PRZYCHODU["nr_dowodu"])
    self._potwierdz_9a.setChecked(DANE_PRZYCHODU["potwierdzono_9a"])
    return QDialog.DialogCode.Accepted


def test_przychod_z_okna_zapisuje_wiersz_dziennik_i_csv(qtbot, watek_kpir, monkeypatch):
    monkeypatch.setattr(ekran_modul._PrzychodDialog, "exec", _wypelnij_i_zatwierdz)
    glowne = OknoGlowne(watek_kpir.cfg, watek_kpir.watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(glowne)
    plik = watek_kpir.cfg.sciezka("eksport") / f"kpir-{ROK}.csv"

    glowne._ekran_ksiega._przycisk_przychod.click()

    qtbot.waitUntil(
        lambda: len(_wiersze_przychodu(watek_kpir.sciezka_bazy)) == 1 and plik.exists(),
        timeout=15000,
    )
    wiersze = [(dowod, Decimal(str(kwota))) for dowod, kwota in _wiersze_przychodu(watek_kpir.sciezka_bazy)]
    assert wiersze == [("PAR/2026/7", Decimal("1234.56"))]
    assert _liczba_dziennika(watek_kpir.sciezka_bazy) == 1
    assert "PAR/2026/7" in plik.read_text(encoding="utf-8")


def test_dialog_przychodu_startuje_pusty_i_nie_zatwierdza_niepelnych_danych(qtbot, monkeypatch):
    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda *a, **k: ostrzezenia.append(a) or QMessageBox.StandardButton.Ok)
    )
    dialog = ekran_modul._PrzychodDialog()
    qtbot.addWidget(dialog)
    zatwierdzone: list[bool] = []
    monkeypatch.setattr(dialog, "accept", lambda: zatwierdzone.append(True))

    # Bez wartości domyślnych: żadne pole, łącznie z datą i kwotą, nie ma tekstu na starcie.
    for pole in (dialog._data, dialog._nip, dialog._opis, dialog._kwota, dialog._dowod):
        assert pole.text() == ""
    assert dialog._potwierdz_9a.isChecked() is False

    dialog._zatwierdz()
    assert zatwierdzone == [] and len(ostrzezenia) == 1

    dialog._data.setText("14.10.2026")
    dialog._nip.setText("1111111111")
    dialog._opis.setText("Sprzedaż bez faktury")
    dialog._kwota.setText("1234,56")
    dialog._dowod.setText("PAR/2026/7")
    dialog._zatwierdz()
    assert zatwierdzone == [] and len(ostrzezenia) == 2, "zła data nie może przejść"

    dialog._data.setText("2026-10-14")
    dialog._zatwierdz()
    assert zatwierdzone == [True]
    # Cały słownik, z ręcznie wpisanymi wartościami: każde pole idzie do właściwego klucza.
    # Kwota zostaje napisem, bo parsuje ją usługa; checkbox art. 9a ust. 3 ma osobny stan.
    oczekiwane = {
        "data_zdarzenia": date(2026, 10, 14),
        "nip_kontrahenta": "1111111111",
        "opis": "Sprzedaż bez faktury",
        "kwota": "1234,56",
        "nr_dowodu": "PAR/2026/7",
        "potwierdzono_9a": False,
    }
    assert dialog.wartosci() == oczekiwane
    dialog._potwierdz_9a.setChecked(True)
    assert dialog.wartosci() == {**oczekiwane, "potwierdzono_9a": True}
