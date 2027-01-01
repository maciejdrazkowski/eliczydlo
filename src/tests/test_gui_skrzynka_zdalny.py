"""Formularz zdarzenia podmiotu w oknie pracującym na kopii z serwera.

Okno nie ma bazy do zapisu: zapis idzie łączem do serwera, a łącze przepuszcza
tylko adaptery z listy `klienci.zdalne`. Test wpisuje datę przyciskiem ekranu i
sprawdza skutek na serwerze, czyli wpis w dzienniku zdarzeń z parsowaną datą
bilansu i brakiem danych tam, gdzie pole było puste.

Serwerem jest baza testu za udawanym łączem (`tests/udawane_lacze_zdalne.py`).
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db, dziennik
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from tests.stare_fikstury import oznacz_podmiot
from tests.test_gui_skrzynka import _cfg, _ekran
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy


@pytest.fixture
def zdalny(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    yield watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait(30000)


def _okresy_zawieszenia(sciezka_bazy) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute("SELECT od, do, rejestr FROM okres_zawieszenia ORDER BY id").fetchall()]
    finally:
        conn.close()


def _ostatni_wpis(sciezka_bazy) -> dict:
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = dziennik.wpisy(conn, uslugi_zdarzenia.ENCJA)
    finally:
        conn.close()
    assert wpisy, "na serwerze nie ma wpisu zdarzenia podmiotu"
    return json.loads(str(wpisy[-1]["dane_po"]))


def test_uchwala_z_ekranu_zapisuje_date_bilansu_na_serwerze(qtbot, zdalny, monkeypatch):
    """Uchwała z dniem bilansowym wpisana w oknie zdalnym: na serwerze w dzienniku
    stoi data bilansu jako data, a puste kwoty jako brak danych (null)."""
    watek, sciezka_bazy = zdalny
    ekran = _ekran(qtbot, watek.cfg_okna, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._zdarzenie_rodzaj.setCurrentIndex(ekran._zdarzenie_rodzaj.findData("uchwala_zatwierdzenia"))
    ekran._zdarzenie_data.setDate(QDate(2027, 6, 30))
    ekran._zdarzenie_bilans.setText("2026-12-31")
    # Zapis zdarzenia pyta o potwierdzenie rodzaju i daty (okno, nie serwer); test je potwierdza.
    pytania: list[str] = []

    def _potwierdz(_rodzic, _tytul, tekst, *_a, **_k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", _potwierdz)

    ekran._przycisk_zdarzenie.click()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=20000)

    assert len(pytania) == 1 and "2027-06-30" in pytania[0]
    assert _ostatni_wpis(sciezka_bazy) == {
        "rodzaj": "uchwala_zatwierdzenia",
        "data": "2027-06-30",
        "forma": None,
        "kapital_grosze": None,
        "udzial_grosze": None,
        "oplaty_grosze": None,
        "bilans": "2026-12-31",
    }


def test_zawieszenie_z_ekranu_zapisuje_okres_na_serwerze(qtbot, zdalny):
    """Zawieszenie wpisane w oknie pracującym na kopii idzie łączem do serwera: na serwerze
    stoi okres z rejestrem CEIDG (działalność jednoosobowa), a koniec zostaje datą.
    Bez wpisu w `klienci.zdalne` okno odmówiłoby przed połączeniem."""
    watek, sciezka_bazy = zdalny
    ekran = _ekran(qtbot, watek.cfg_okna, watek)
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    ekran._zawieszenie_od.setText("2027-02-01")
    ekran._zawieszenie_do.setText("2027-03-31")
    ekran._zawieszenie_podstawa.setText("wniosek CEIDG 1/2027")

    ekran._przycisk_zawieszenie.click()
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=20000)

    assert _okresy_zawieszenia(sciezka_bazy) == [("2027-02-01", "2027-03-31", "ceidg")]
