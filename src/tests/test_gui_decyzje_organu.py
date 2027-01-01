"""Okno: decyzje organu o ratach (przycisk „Decyzje organu” na Skrzynce pracy).

Dialog wywołuje te same funkcje co CLI `podatki decyzja` i strona (`klienci.polecenia`).
Testy sprawdzają wiersze w bazie i wpis w dzienniku, a nie tylko stan kontrolek.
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
from eliczydlo.gui.dialogi_decyzje_organu import (
    DialogDecyzjeOrganu,
    DialogDodajDecyzje,
    DialogZaplacRate,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.stare_fikstury import oznacz_podmiot

_RATY = ["2027-03-20:2000", "2027-04-20:2000", "2027-05-20:2000", "2027-06-20:2000", "2027-07-20:2000", "2027-08-20:2000"]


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


def _wpisy_dziennika(cfg: Konfiguracja, operacja: str) -> int:
    return int(_zapytaj(cfg, f"SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = '{operacja}'")[0][0])


_RATY_DRUGIEJ = ["2027-04-25:1000", "2027-05-25:1000"]


def _wypelnij_dodaj(dialog: DialogDodajDecyzje, raty: list[str], okres: str, kwota: str) -> None:
    dialog._zobowiazanie.setCurrentIndex(dialog._zobowiazanie.findData("doplata-zeznania"))
    dialog._okres.setText(okres)
    dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData("podatek"))
    dialog._data_decyzji.setText("2027-03-01")
    dialog._kwota.setText(kwota)
    dialog._raty.setPlainText("\n".join(raty))


def _dialog_dodaj(monkeypatch: pytest.MonkeyPatch, raty: list[str], okres: str = "2026", kwota: str = "12000") -> None:
    def exec_(self: DialogDodajDecyzje) -> QDialog.DialogCode:
        _wypelnij_dodaj(self, raty, okres, kwota)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogDodajDecyzje, "exec", exec_)


def _dwie_decyzje(qtbot, okno: DialogDecyzjeOrganu, pomost_zadan, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pierwsza decyzja: 6 rat (2026, 12000 zł). Druga: 2 raty po 1000 zł (2025, 2000 zł). Oba zapisy idą przez okno."""
    for okres, kwota, raty, wierszy in (("2026", "12000", _RATY, 6), ("2025", "2000", _RATY_DRUGIEJ, 8)):
        _dialog_dodaj(monkeypatch, raty, okres=okres, kwota=kwota)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "decyzje_organu_dodaj"
        ):
            okno._przycisk_dodaj.click()
        qtbot.waitUntil(lambda: okno._tabela.rowCount() == wierszy, timeout=10000)


def _wiersz_raty(okno: DialogDecyzjeOrganu, decyzja_id: int, nr: int) -> int:
    """Wiersz tabeli z ratą `nr` decyzji `decyzja_id`: kolumna 0 to „nr decyzji”, kolumna 4 to numer raty."""
    for wiersz in range(okno._tabela.rowCount()):
        if okno._tabela.item(wiersz, 0).text() == f"nr {decyzja_id}" and okno._tabela.item(wiersz, 4).text() == str(nr):
            return wiersz
    raise AssertionError(f"Brak w tabeli raty {nr} decyzji {decyzja_id}.")


def _dialog_zaplac(monkeypatch: pytest.MonkeyPatch, data: str, kwota: str) -> None:
    def exec_(self: DialogZaplacRate) -> QDialog.DialogCode:
        self._data.setText(data)
        self._kwota.setText(kwota)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogZaplacRate, "exec", exec_)


def test_dialog_dodania_oddaje_pola_pod_nazwami_adaptera_bez_wartosci_domyslnych(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_decyzje_organu).parameters) - {"cfg", "conn", "kontekst"}
    dialog = DialogDodajDecyzje()
    qtbot.addWidget(dialog)

    wartosci = dialog.wartosci()

    assert set(wartosci) == parametry
    # Program nie zgaduje: zobowiązanie, rodzaj, daty, kwota i raty startują puste.
    assert wartosci["zobowiazanie"] == ""
    assert wartosci["rodzaj"] == ""
    assert wartosci["data_decyzji"] == ""
    assert wartosci["kwota"] == ""
    assert wartosci["raty"] == []
    assert wartosci["doreczono"] is None
    assert dialog._zobowiazanie.currentIndex() == 0


def test_dialog_zaplaty_oddaje_pola_pod_nazwami_adaptera_bez_wartosci_domyslnych(qtbot):
    parametry = set(inspect.signature(polecenia.zaplac_rate_decyzji).parameters) - {
        "cfg",
        "conn",
        "kontekst",
        "decyzja_id",
        "rata_nr",
    }
    dialog = DialogZaplacRate("Decyzja nr 1, rata nr 1")
    qtbot.addWidget(dialog)

    assert set(dialog.wartosci()) == parametry
    assert set(dialog.wartosci().values()) == {""}


def test_dodanie_decyzji_z_okna_zapisuje_raty_i_wpis_w_dzienniku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogDecyzjeOrganu(cfg, watek)
    qtbot.addWidget(okno)
    _dialog_dodaj(monkeypatch, _RATY)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "decyzje_organu_dodaj",
    ):
        okno._przycisk_dodaj.click()
    qtbot.waitUntil(lambda: okno._tabela.rowCount() == 6, timeout=10000)

    assert _zapytaj(cfg, "SELECT zobowiazanie, CAST(kwota AS REAL) FROM decyzja_organu") == [("doplata-zeznania", 12000.0)]
    assert _zapytaj(cfg, "SELECT termin FROM decyzja_organu_rata WHERE nr = 1") == [("2027-03-22",)]
    assert _wpisy_dziennika(cfg, "decyzja_organu_dodana") == 1
    assert okno._tabela.item(0, 5).text() == "2027-03-22"


def test_wplata_raty_z_zaznaczonego_wiersza_zapisuje_wplate(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Dwie decyzje w oknie. Wpłata 1000 zł na ratę 2 drugiej decyzji (wiersz zaznaczony) trafia do raty 2 tej
    decyzji i tylko do niej: w bazie para (decyzja_id, nr) to dokładnie (druga, 2), a pierwsza decyzja nie ma wpłat."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogDecyzjeOrganu(cfg, watek)
    qtbot.addWidget(okno)
    _dwie_decyzje(qtbot, okno, pomost_zadan, monkeypatch)
    decyzja_pierwsza, decyzja_druga = [w[0] for w in _zapytaj(cfg, "SELECT id FROM decyzja_organu ORDER BY id")]

    okno._tabela.setCurrentCell(_wiersz_raty(okno, decyzja_druga, 2), 0)
    assert okno._przycisk_zaplac.isEnabled()

    _dialog_zaplac(monkeypatch, "2027-04-26", "1000")
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "decyzje_organu_zaplac"
    ):
        okno._przycisk_zaplac.click()
    wiersz = _wiersz_raty(okno, decyzja_druga, 2)
    qtbot.waitUntil(lambda: float(okno._tabela.item(wiersz, 7).text()) == 1000.0, timeout=10000)

    assert _zapytaj(
        cfg,
        "SELECT r.decyzja_id, r.nr, CAST(w.kwota AS REAL) FROM decyzja_organu_wplata AS w "
        "JOIN decyzja_organu_rata AS r ON r.id = w.rata_id",
    ) == [(decyzja_druga, 2, 1000.0)]
    assert _wpisy_dziennika(cfg, "decyzja_organu_rata_zaplacona") == 1
    assert float(okno._tabela.item(wiersz, 8).text()) == 0.0


def test_wplata_ponad_rate_pokazuje_odmowe_i_nic_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogDecyzjeOrganu(cfg, watek)
    qtbot.addWidget(okno)
    _dialog_dodaj(monkeypatch, _RATY)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "decyzje_organu_dodaj"):
        okno._przycisk_dodaj.click()
    qtbot.waitUntil(lambda: okno._tabela.rowCount() == 6, timeout=10000)
    okno._tabela.setCurrentCell(0, 0)

    _dialog_zaplac(monkeypatch, "2027-03-21", "2000,01")
    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        okno._przycisk_zaplac.click()
    qtbot.waitUntil(lambda: "przekracza" in okno._komunikat.text(), timeout=10000)

    assert _zapytaj(cfg, "SELECT COUNT(*) FROM decyzja_organu_wplata") == [(0,)]


def test_usuniecie_zaznaczonej_decyzji_kasuje_tylko_jej_raty(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Dwie decyzje. Usunięcie zaznaczonej drugiej kasuje ją z ratami; pierwsza z sześcioma ratami zostaje
    nietknięta, a w dzienniku jest wpis z numerem usuniętej decyzji."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogDecyzjeOrganu(cfg, watek)
    qtbot.addWidget(okno)
    _dwie_decyzje(qtbot, okno, pomost_zadan, monkeypatch)
    decyzja_pierwsza, decyzja_druga = [w[0] for w in _zapytaj(cfg, "SELECT id FROM decyzja_organu ORDER BY id")]

    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    okno._tabela.setCurrentCell(_wiersz_raty(okno, decyzja_druga, 1), 0)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "decyzje_organu_usun"):
        okno._przycisk_usun.click()
    qtbot.waitUntil(lambda: okno._tabela.rowCount() == 6, timeout=10000)

    assert _zapytaj(cfg, "SELECT id FROM decyzja_organu") == [(decyzja_pierwsza,)]
    assert _zapytaj(cfg, "SELECT decyzja_id, COUNT(*) FROM decyzja_organu_rata GROUP BY decyzja_id") == [
        (decyzja_pierwsza, 6)
    ]
    assert _zapytaj(cfg, "SELECT encja_id FROM dziennik_zdarzen WHERE operacja = 'decyzja_organu_usunieta'") == [
        (decyzja_druga,)
    ]


def test_usuniecie_po_odpowiedzi_nie_nie_kasuje_decyzji(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Odpowiedź „Nie” w pytaniu o usunięcie zostawia decyzję z ratami i nie wysyła zapisu do usługi. Sprawdzane
    przed kliknięciem zapisu w tle, więc brak wysyłki jest widoczny od razu."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogDecyzjeOrganu(cfg, watek)
    qtbot.addWidget(okno)
    _dialog_dodaj(monkeypatch, _RATY)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "decyzje_organu_dodaj"):
        okno._przycisk_dodaj.click()
    qtbot.waitUntil(lambda: okno._tabela.rowCount() == 6, timeout=10000)

    wyslane: list[tuple[object, ...]] = []
    monkeypatch.setattr(okno._kontekst, "wyslij", lambda *a, **_k: wyslane.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.No)
    okno._tabela.setCurrentCell(3, 0)
    okno._przycisk_usun.click()

    assert wyslane == []
    assert _zapytaj(cfg, "SELECT COUNT(*) FROM decyzja_organu") == [(1,)]
    assert _zapytaj(cfg, "SELECT COUNT(*) FROM decyzja_organu_rata") == [(6,)]
    assert _wpisy_dziennika(cfg, "decyzja_organu_usunieta") == 0


def test_przyciski_zaplac_i_usun_wylaczone_bez_zaznaczenia(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogDecyzjeOrganu(cfg, watek)
    qtbot.addWidget(okno)

    assert not okno._przycisk_zaplac.isEnabled()
    assert not okno._przycisk_usun.isEnabled()
