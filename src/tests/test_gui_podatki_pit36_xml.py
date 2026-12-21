"""Dialog danych zeznania PIT-36 i karta ulg na ekranie Podatki.

Pola dialogu idą do `polecenia.zapisz_dane_pit36` jako napisy pod nazwami
parametrów usługi. Test pilnuje, że dialog nie gubi i nie dokłada żadnego pola
względem adaptera, i że napis z pola wraca bez spacji na brzegach.

Karta ulg działa na prawdziwym `WatekBazy`: dodanie dziecka zapisuje wiersz i
wpis w dzienniku, IKZE ponad limit odmawia bez wiersza, a usunięcie kasuje wiersz.
Asercje idą na bazę, nie na tekst okna."""

from __future__ import annotations

import inspect
from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox, QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_pit36_xml import DialogDanePit36, DialogUlgaPit36
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy


def test_dialog_oddaje_pola_pod_nazwami_parametrow_uslugi(qtbot):
    dialog = DialogDanePit36(2026)
    qtbot.addWidget(dialog)
    dialog._pola["wojewodztwo"].setText("  mazowieckie ")

    parametry = set(inspect.signature(polecenia.zapisz_dane_pit36).parameters) - {"cfg", "conn", "rok", "kontekst"}
    wartosci = dialog.wartosci()

    assert set(wartosci) == parametry
    assert wartosci["wojewodztwo"] == "mazowieckie"
    assert wartosci["ulica"] == ""


def test_dialog_ulgi_oddaje_pola_rodzaju_pod_nazwami_adaptera_bez_wartosci_domyslnych(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_ulge_pit36).parameters) - {
        "cfg",
        "conn",
        "rok",
        "rodzaj",
        "kontekst",
    }
    dialog = DialogUlgaPit36(2026)
    qtbot.addWidget(dialog)
    assert dialog.rodzaj() is None
    assert dialog.wartosci() == {}

    for rodzaj, oczekiwane in (
        (
            "dziecko",
            {"imie", "nazwisko", "data_urodzenia", "pesel", "miesiace", "odlicza", "samotnie_wychowuje", "ma_orzeczenie"},
        ),
        ("ikze", {"data_wplaty", "kwota"}),
        ("darowizna", {"rodzaj_darowizny", "nazwa", "identyfikator", "kraj", "kwota"}),
        ("internet", {"wydatki", "rok_pierwszego"}),
    ):
        dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData(rodzaj))
        wartosci = dialog.wartosci()
        assert set(wartosci) == oczekiwane
        assert set(wartosci) <= parametry
        # Program nie zgaduje: żadne pole nie startuje z wartością (ani kraju, ani „podatnik”).
        assert set(wartosci.values()) == {""}


def _wypelnij(dialog: DialogUlgaPit36, rodzaj: str, pola: dict[str, str]) -> None:
    dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData(rodzaj))
    for klucz, wartosc in pola.items():
        widzet = dialog._pola[klucz]
        if isinstance(widzet, QComboBox):
            widzet.setCurrentIndex(widzet.findData(wartosc))
        else:
            widzet.setText(wartosc)


def _dialog_ulgi(monkeypatch: pytest.MonkeyPatch, rodzaj: str, pola: dict[str, str]) -> None:
    """Dialog wpisany jak przez człowieka, a potem zatwierdzony."""

    def exec_(self: DialogUlgaPit36) -> QDialog.DialogCode:
        _wypelnij(self, rodzaj, pola)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogUlgaPit36, "exec", exec_)


_DZIECKO = {
    "imie": "Jan",
    "nazwisko": "Testowy",
    "data_urodzenia": "2015-05-01",
    "pesel": "",
    "miesiace": "12",
    "odlicza": "podatnik",
}
_IKZE_PIERWSZA = {"data_wplaty": "2026-03-01", "kwota": "16000,00"}
_IKZE_PONAD_LIMIT = {"data_wplaty": "2026-09-01", "kwota": "957,01"}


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


def _ekran(qtbot, tmp_path: Path, pomost_zadan) -> tuple[Konfiguracja, WatekBazy, EkranPodatki]:
    cfg = _cfg(tmp_path)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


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


def test_dziecko_z_karty_ulg_zapisuje_wiersz_i_wpis_w_dzienniku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    _dialog_ulgi(monkeypatch, "dziecko", _DZIECKO)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    assert _zapytaj(cfg, "SELECT imie, miesiace, odlicza FROM zeznanie_pit36_dziecko") == [
        ("Jan", 12, "podatnik")
    ]
    assert _wpisy_dziennika(cfg, "ulga_pit36_dodana") == 1
    assert panel._tabela_ulg.item(0, 0).text() == "Dziecko"


def test_ikze_ponad_limit_odmawia_bez_wiersza_i_pokazuje_powod(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Limit 16 956 zł w 2026: 16 000,00 zł + 957,01 zł = 16 957,01 zł. Druga wpłata
    odmawia, nie zostaje wiersz ani wpis w dzienniku, a komunikat podaje limit."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)

    _dialog_ulgi(monkeypatch, "ikze", _IKZE_PIERWSZA)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    _dialog_ulgi(monkeypatch, "ikze", _IKZE_PONAD_LIMIT)
    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: "16956" in panel._komunikat_ulg.text(), timeout=10000)

    assert panel._przycisk_ulga_dodaj.isEnabled()
    assert len(_zapytaj(cfg, "SELECT id FROM zeznanie_pit36_ikze_wplata")) == 1
    assert _wpisy_dziennika(cfg, "ulga_pit36_dodana") == 1


def test_usuniecie_wybranej_ulgi_kasuje_wiersz_i_zostawia_wpis(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    _dialog_ulgi(monkeypatch, "dziecko", _DZIECKO)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_dodaj",
    ):
        panel._przycisk_ulga_dodaj.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 1, timeout=10000)

    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    panel._tabela_ulg.setCurrentCell(0, 0)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "podatki_pit36_ulga_usun",
    ):
        panel._przycisk_ulga_usun.click()
    qtbot.waitUntil(lambda: panel._tabela_ulg.rowCount() == 0, timeout=10000)

    assert _zapytaj(cfg, "SELECT COUNT(*) FROM zeznanie_pit36_dziecko")[0][0] == 0
    assert _wpisy_dziennika(cfg, "ulga_pit36_usunieta") == 1


def test_wydruk_pit36_bez_danych_odmawia_bez_pliku_i_odblokowuje_przycisk(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Bez skali i danych zeznania wydruk odmawia (usługa, przez prawdziwy `WatekBazy`):
    na dysku nie ma pliku, a przycisk wraca do stanu gotowego z powodem na ekranie."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk_wydruk.click()
    qtbot.waitUntil(lambda: panel._przycisk_wydruk.isEnabled(), timeout=10000)

    assert "Nie zapisano wydruku" in panel._komunikat.text()
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.md").exists()
