"""Panel „Zeznanie CIT-8 (plik XML)” w oknie: pytania, odpowiedź, odczyt i odmowa bez pliku.

Panel woła te same funkcje co CLI i strona (`klienci.polecenia`) przez wątek bazy.
Test działa w oknie PySide6, więc biegnie w GitHub Actions (`tests.yml`), nie lokalnie."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_cit8 import _POL_ODLICZENIE, _POL_ODPOWIEDZ, _POL_PLIK, _POL_STRATA, PanelCit8
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

pytestmark = pytest.mark.gui


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _panel(qtbot, tmp_path: Path, pomost_zadan, zamknij_watek):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(tmp_path / "spolka")
    watek = WatekBazy(cfg, wynik.sciezka_bazy)
    pomost_zadan.sledz(watek)
    zamknij_watek.append(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    panel = PanelCit8(cfg, watek)
    qtbot.addWidget(panel)
    return cfg, watek, panel


def test_panel_pokazuje_wszystkie_pytania_z_etykietami(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg, _watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    assert panel._pole.count() == len(polecenia.ETYKIETY_ODPOWIEDZI_CIT8)
    assert panel._pole.itemData(0) == next(iter(polecenia.ETYKIETY_ODPOWIEDZI_CIT8))


def test_plik_bez_roku_nie_leci_do_uslugi(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg, _, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._zapisz_plik()
    assert panel._komunikat.text() == "Najpierw wybierz rok zeznania."
    assert not list((tmp_path / "spolka" / "dane" / "eksport").glob("*-cit8.xml"))


def test_zapis_odpowiedzi_idzie_przez_watek_i_pokazuje_potwierdzenie(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok.setValue(2026)
    panel._pole.setCurrentIndex(0)
    panel._wartosc.setCurrentIndex(2)  # nie
    with pomost_zadan.czekaj_na(qtbot, _POL_ODPOWIEDZ, timeout=10000):
        panel._zapisz_odpowiedz()
    assert panel._komunikat.text() == "Odpowiedź zapisana."


def test_zeznanie_bez_wzoru_pokazuje_odmowe_i_nie_zostawia_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg, _, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok.setValue(2025)  # brak wzoru CIT-8 za 2025 r.
    panel._zapisz_plik()
    # Odmowa idzie przez router błędów, nie przez `wynik_gotowy`: czekamy na jej skutek w panelu.
    qtbot.waitUntil(lambda: panel._przycisk_plik.isEnabled() and "2025" in panel._komunikat.text(), timeout=10000)
    assert "Program nie zna wzoru zeznania CIT-8 za rok 2025" in panel._komunikat.text()
    assert not list((tmp_path / "spolka" / "dane" / "eksport").glob("*-cit8.xml"))


def test_strata_bez_roku_nie_leci_do_uslugi(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg, _, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._zapisz_strate()
    assert panel._komunikat.text() == "Najpierw wybierz rok powstania straty."


def test_strata_i_odliczenie_zapisuja_sie_przez_watek(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("100000,00")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRATA, timeout=10000):
        panel._zapisz_strate()
    assert panel._komunikat.text() == "Strata zapisana."

    panel._rok.setValue(2027)
    panel._strata_odliczenia.setValue(2026)
    panel._kwota_odliczenia.setText("50000,00")
    with pomost_zadan.czekaj_na(qtbot, _POL_ODLICZENIE, timeout=10000):
        panel._zapisz_odliczenie()
    assert panel._komunikat.text() == "Odliczenie straty zapisane."

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT rok_powstania, kwota_grosze FROM cit_strata").fetchall() == [(2026, 10000000)]
        assert conn.execute("SELECT rok, kwota_grosze, jednorazowe FROM cit_odliczenie_straty").fetchall() == [
            (2027, 5000000, 0)
        ]
    finally:
        conn.close()


def test_zapis_straty_odswieza_tabele_strat_firmy(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Tabela pokazuje straty całej firmy z tej samej funkcji co CLI; po zapisie straty odczyt odświeża się sam.
    _cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    assert panel._tabela_strat.rowCount() == 0

    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("100000,00")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRATA, timeout=10000):
        panel._zapisz_strate()

    qtbot.waitUntil(lambda: panel._tabela_strat.rowCount() == 1, timeout=10000)
    assert panel._tabela_strat.item(0, 0).text() == "2026"


def test_drugie_jednorazowe_odmawia_bez_zapisu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("12000000,00")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRATA, timeout=10000):
        panel._zapisz_strate()

    panel._rok.setValue(2027)
    panel._strata_odliczenia.setValue(2026)
    panel._kwota_odliczenia.setText("5000000,00")
    panel._jednorazowe.setChecked(True)
    with pomost_zadan.czekaj_na(qtbot, _POL_ODLICZENIE, timeout=10000):
        panel._zapisz_odliczenie()

    panel._rok.setValue(2028)
    panel._kwota_odliczenia.setText("5000000,00")
    panel._jednorazowe.setChecked(True)
    panel._zapisz_odliczenie()
    # Odmowa idzie przez router błędów, nie przez `wynik_gotowy`: czekamy na jej skutek w panelu.
    qtbot.waitUntil(lambda: "raz dla jednej straty" in panel._komunikat.text(), timeout=10000)

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM cit_odliczenie_straty").fetchone()[0] == 1
    finally:
        conn.close()


def test_odliczenie_ponad_polowe_odmawia_bez_zapisu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("100000,00")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRATA, timeout=10000):
        panel._zapisz_strate()

    panel._rok.setValue(2027)
    panel._strata_odliczenia.setValue(2026)
    panel._kwota_odliczenia.setText("50001,00")
    panel._zapisz_odliczenie()
    # Odmowa idzie przez router błędów, nie przez `wynik_gotowy`: czekamy na jej skutek w panelu.
    qtbot.waitUntil(lambda: "przekracza" in panel._komunikat.text(), timeout=10000)

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM cit_odliczenie_straty").fetchone()[0] == 0
    finally:
        conn.close()


def test_usuniecie_odliczenia_potwierdzone_zdejmuje_wiersz_i_zostawia_strate(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("100000,00")
    with qtbot.waitSignal(watek.wynik_gotowy, timeout=10000):
        panel._zapisz_strate()
    panel._rok.setValue(2027)
    panel._strata_odliczenia.setValue(2026)
    panel._kwota_odliczenia.setText("50000,00")
    with qtbot.waitSignal(watek.wynik_gotowy, timeout=10000):
        panel._zapisz_odliczenie()

    # Potwierdzenie w dialogu zastępujemy zgodą; sam przycisk idzie tą samą drogą co u użytkownika.
    monkeypatch.setattr("eliczydlo.gui.dialogi_cit8.potwierdz_nieodwracalne", lambda *a, **k: True)
    panel._przycisk_usun_odliczenie.click()
    # Po każdym zapisie okno czyta listę strat, więc pierwszy sygnał może być odczytem sprzed kliknięcia.
    qtbot.waitUntil(lambda: panel._komunikat.text() == "Odliczenie straty usunięte.", timeout=10000)

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM cit_odliczenie_straty").fetchone()[0] == 0
        assert conn.execute("SELECT rok_powstania, kwota_grosze FROM cit_strata").fetchall() == [(2026, 10000000)]
    finally:
        conn.close()


def test_usuniecie_odliczenia_za_inny_rok_odmawia_i_nic_nie_usuwa(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("100000,00")
    with qtbot.waitSignal(watek.wynik_gotowy, timeout=10000):
        panel._zapisz_strate()
    panel._rok.setValue(2027)
    panel._strata_odliczenia.setValue(2026)
    panel._kwota_odliczenia.setText("50000,00")
    with qtbot.waitSignal(watek.wynik_gotowy, timeout=10000):
        panel._zapisz_odliczenie()

    # Za 2028 r. odliczenia nie ma: odmowa z komunikatem, odliczenie za 2027 r. zostaje.
    monkeypatch.setattr("eliczydlo.gui.dialogi_cit8.potwierdz_nieodwracalne", lambda *a, **k: True)
    panel._rok.setValue(2028)
    panel._przycisk_usun_odliczenie.click()
    qtbot.waitUntil(lambda: "nie ma odliczenia" in panel._komunikat.text(), timeout=10000)

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT rok, kwota_grosze FROM cit_odliczenie_straty").fetchall() == [(2027, 5000000)]
    finally:
        conn.close()


def test_usuniecie_straty_przyciskiem_zdejmuje_wpis(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    # Strata 100 000 zł wpisana za zły rok: przycisk po potwierdzeniu zdejmuje wiersz, bez odliczeń.
    cfg, watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok_straty.setValue(2026)
    panel._kwota_straty.setText("100000,00")
    with pomost_zadan.czekaj_na(qtbot, _POL_STRATA, timeout=10000):
        panel._zapisz_strate()

    monkeypatch.setattr("eliczydlo.gui.dialogi_cit8.potwierdz_nieodwracalne", lambda *a, **k: True)
    panel._przycisk_usun_strate.click()
    qtbot.waitUntil(lambda: panel._komunikat.text() == "Strata usunięta.", timeout=10000)

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM cit_strata").fetchone()[0] == 0
    finally:
        conn.close()


def test_zmiana_roku_czysci_odczyt_i_wydruk(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Odczyt i wydruk z 2026 nie mogą zostać pod numerem 2027: przed zmianą roku są tam tekstowe
    # ślady, a po zmianie mają być puste.
    _cfg, _watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    panel._rok.setValue(2026)
    panel._odczyt.setPlainText("stare odpowiedzi")
    panel._wydruk.setPlainText("stary wydruk")
    panel._rok.setValue(2027)
    assert panel._odczyt.toPlainText() == ""
    assert panel._wydruk.toPlainText() == ""


def test_odczyt_po_zapisie_pokazuje_rok_pytanie_i_nowa_odpowiedz(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Pierwsze pytanie w liście dostaje „nie”; odczyt ma pokazać rok, etykietę pytania i ten właśnie zapis.
    _cfg, _watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    pole = panel._pole.itemData(0)
    etykieta = polecenia.ETYKIETY_ODPOWIEDZI_CIT8[pole]
    panel._rok.setValue(2026)
    panel._pole.setCurrentIndex(0)
    panel._wartosc.setCurrentIndex(2)  # nie
    with pomost_zadan.czekaj_na(qtbot, _POL_ODPOWIEDZ, timeout=10000):
        panel._zapisz_odpowiedz()
    qtbot.waitUntil(lambda: "Odpowiedzi CIT-8 za 2026:" in panel._odczyt.toPlainText(), timeout=10000)
    assert f"{etykieta}: nie" in panel._odczyt.toPlainText()


def test_komunikat_odmowy_zawija_sie_i_daje_sie_zaznaczyc(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Pierwszy eksport bez odpowiedzi ma komunikat z listą 15 pól: 300 znaków w jednej linii rozpycha okno.
    from PySide6.QtCore import Qt

    _cfg, _watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    assert panel._komunikat.wordWrap() is True
    assert panel._komunikat.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse


def test_eksport_zapisujacy_strate_odswieza_tabele_strat(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    # Eksport zamkniętego roku zapisuje stratę (uslugi.cit8, `zamkniety_rok`). Tabela strat firmy ma ją pokazać
    # od razu, bez zamykania i otwierania okna. Plik i wynik są atrapami: test sprawdza tabelę, nie XML.
    from datetime import date as data_kalendarzowa
    from decimal import Decimal

    from eliczydlo.uslugi.cit8 import Cit8Wynik

    _cfg, _watek, panel = _panel(qtbot, tmp_path, pomost_zadan, zamknij_watek)
    assert panel._tabela_strat.rowCount() == 0

    def falszywy_eksport(cfg_, conn, rok, *, kontekst):
        conn.execute("INSERT INTO cit_strata (rok_powstania, kwota_grosze, zrodlo) VALUES (2025, 10000000, 'zamkniety_rok')")
        conn.commit()
        return Cit8Wynik(
            rok=rok,
            sciezka=tmp_path / "cit8.xml",
            sha256="0" * 64,
            zalacznik_cit8o=False,
            termin=data_kalendarzowa(2026, 3, 31),
            dochod=Decimal(0),
            odliczenie_straty=Decimal(0),
            podstawa=Decimal(0),
            podatek=Decimal(0),
            zaliczki=Decimal(0),
            do_zaplaty=Decimal(0),
            nadplata=Decimal(0),
            wiersze=(),
        )

    monkeypatch.setattr(polecenia, "zapisz_xml_cit8", falszywy_eksport)
    panel._rok.setValue(2025)
    with pomost_zadan.czekaj_na(qtbot, _POL_PLIK, timeout=10000):
        panel._zapisz_plik()

    qtbot.waitUntil(lambda: panel._tabela_strat.rowCount() == 1, timeout=10000)
    assert panel._tabela_strat.item(0, 0).text() == "2025"
