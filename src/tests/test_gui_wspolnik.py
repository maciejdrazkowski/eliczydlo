"""Okno Podatki: panel wspólnika jednoosobowej spółki z o.o. i wybór „Wspólnik” w zgłoszeniach ZUS.

Prawdziwy `WatekBazy` i prawdziwe usługi: wpis do KRS zapisuje okres w bazie, ZUA wspólnika powstaje z kodem
05 43 00 i terminem 8.03.2027 za wpis 1.03.2027, a składka za miesiąc, której fikstura nie obejmuje, to odmowa
pokazana w panelu. PESEL płatnika jest zmyślony (dane testowe ZUS).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import contextlib
import sqlite3
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui.dialogi_wspolnik import _ZDANIE_BEZ_ODPOWIEDZI_CHOROBOWEJ
from eliczydlo.gui.screens.kartoteka_placowa import EkranKartotekaPlacowa
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.test_gui_podatki_dra_kedu import _ekran


def _zgloszenia_zus(qtbot, cfg, watek):
    """Panel ZUS żyje na ekranie „Osoby i umowy”; ekran trzymany w zmiennej, bo panel należy do niego."""
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran, ekran.panel_zgloszenia_zus


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _wiersze_okresow(sciezka_bazy: Path) -> list[tuple]:
    conn = sqlite3.connect(sciezka_bazy)
    try:
        return conn.execute("SELECT obowiazuje_od, obowiazuje_do FROM okres_wspolnika").fetchall()
    finally:
        conn.close()


def test_wpis_wspolnika_w_panelu_zapisuje_okres_i_zua_z_kodem_wspolnika(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik

    panel._pole_wpis.setText("2027-03-01")
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)
    assert _wiersze_okresow(sciezka_bazy) == [("2027-03-01", None)]

    # ZUA wymaga danych z karty osoby: obywatelstwa, adresu i kodów. Bez nich usługa odmawia.
    # Zbieg z JDG wymaga wybranego tytułu składek; wybór w panelu ma swój test niżej.
    with contextlib.closing(sqlite3.connect(sciezka_bazy)) as conn, conn:
        conn.execute(SQL_DANE_OSOBY)
        conn.execute(
            "INSERT INTO wspolnik_tytul_skladek (okres_id, od_miesiaca, tytul_skladek) "
            "SELECT id, substr(obowiazuje_od, 1, 7) || '-01', 'wspolnik' FROM okres_wspolnika"
        )
        # ZUA wspólnika wymaga też odpowiedzi o dobrowolną chorobową.
        conn.execute("UPDATE okres_wspolnika SET chorobowa = 0")
        # Etat z fikstury (5000 zł od 2026-07) jest co najmniej minimalny, więc za 2027-03 składki wspólnika byłyby
        # dobrowolne (art. 9 ust. 1 u.s.u.s.) i ZUA by nie powstało. Okno etatu kończy się przed wpisem wspólnika:
        # bez podstawy z etatu składki są obowiązkowe (art. 6 ust. 1 pkt 5 u.s.u.s.).
        conn.execute("UPDATE podstawa_etatu SET miesiac_do = '2026-12' WHERE miesiac_do IS NULL")

    kartoteka, zgloszenia = _zgloszenia_zus(qtbot, cfg, watek)
    qtbot.waitUntil(lambda: zgloszenia._wybor_osoby.findData("wspolnik") != -1, timeout=10000)
    zgloszenia._wybor_osoby.setCurrentIndex(zgloszenia._wybor_osoby.findData("wspolnik"))
    # Zasłona wczytywania wyłącza całą kartotekę: klik wcześniej nic nie zleca.
    qtbot.waitUntil(zgloszenia._przycisk.isEnabled, timeout=10000)
    zgloszenia._przycisk.click()
    # Odmowa panelu idzie do komunikatu: czekamy na plik albo na ten komunikat, a asercja pokazuje jego treść.
    qtbot.waitUntil(
        lambda: zgloszenia.ostatni_plik is not None or "nie powstało" in zgloszenia._komunikat.text(),
        timeout=10000,
    )
    assert zgloszenia.ostatni_plik is not None, zgloszenia._komunikat.text()

    assert zgloszenia.ostatni_plik.sciezka.name == "ZUA-wspolnik-2027-03-01-054300.xml"
    assert zgloszenia.ostatni_plik.kod_tytulu == "054300"
    assert "termin zgłoszenia: 2027-03-08" in zgloszenia._wydruk.toPlainText()


def test_tytul_skladek_w_panelu_wybiera_wspolnika_w_najnowszym_okresie(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik

    panel._pole_wpis.setText("2027-03-01")
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)

    panel._wybor_tytulu.setCurrentIndex(panel._wybor_tytulu.findData("wspolnik"))
    panel._przycisk_tytulu.click()
    qtbot.waitUntil(lambda: "Zapisano tytuł składek" in panel._komunikat.text(), timeout=10000)

    polaczenie = sqlite3.connect(sciezka_bazy)
    try:
        assert polaczenie.execute("SELECT tytul_skladek FROM wspolnik_tytul_skladek").fetchone()[0] == "wspolnik"
    finally:
        polaczenie.close()


def test_skladka_wspolnika_bez_wartosci_na_rok_pokazuje_odmowe_w_panelu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch, przecietne_iv_kw
):
    pokazane: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.dialogi_wspolnik.pokaz_blad_domenowy", lambda _ekran, wyjatek: pokazane.append(str(wyjatek))
    )
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik
    przecietne_iv_kw(2027, None)

    panel._pole_wpis.setText("2027-03-01")
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)

    panel._pole_miesiac.setText("2027-03")
    panel._przycisk_skladka.click()
    qtbot.waitUntil(lambda: "Nie wykonano" in panel._komunikat.text(), timeout=10000)
    assert "2027" in panel._komunikat.text()
    assert pokazane and "przeciętnego" in pokazane[0]


def test_wykreslenie_z_panelu_zamyka_okres_wspolnika_w_bazie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik

    panel._pole_wpis.setText("2027-03-01")
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)

    panel._pole_wykreslenie.setText("2027-06-30")
    panel._przycisk_wykreslenie.click()
    qtbot.waitUntil(lambda: "Zapisano wykreślenie wspólnika z KRS" in panel._komunikat.text(), timeout=10000)

    assert _wiersze_okresow(sciezka_bazy) == [("2027-03-01", "2027-06-30")]


def test_wykreslenie_bez_otwartego_okresu_odmawia_i_nic_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    pokazane: list[str] = []
    monkeypatch.setattr(
        "eliczydlo.gui.dialogi_wspolnik.pokaz_blad_domenowy", lambda _ekran, wyjatek: pokazane.append(str(wyjatek))
    )
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik

    panel._pole_wykreslenie.setText("2027-06-30")
    panel._przycisk_wykreslenie.click()
    qtbot.waitUntil(lambda: "Nie wykonano" in panel._komunikat.text(), timeout=10000)

    assert "Nie ma otwartego okresu wspólnika do zamknięcia" in panel._komunikat.text()
    assert pokazane and "Nie ma otwartego okresu wspólnika" in pokazane[0]
    assert _wiersze_okresow(sciezka_bazy) == []


def test_odswiezenie_listy_po_zapisie_zostawia_potwierdzenie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Po zapisie wpisu lista okresów odświeża się sama, a zdanie o zapisie zostaje. Zdanie z liczbą okresów
    pojawia się dopiero po kliknięciu „Odśwież okresy”."""
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik

    panel._pole_wpis.setText("2027-03-01")
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)
    qtbot.waitUntil(lambda: panel._wybor_okresu.count() == 1, timeout=10000)
    assert "Zapisano wpis wspólnika" in panel._komunikat.text()

    panel._przycisk_odswiez.click()
    qtbot.waitUntil(lambda: panel._komunikat.text() == "Okresy wspólnika: 1.", timeout=10000)


def _zaloz_okres_do_wykreslenia(qtbot, panel) -> None:
    panel._pole_wpis.setText("2027-03-01")
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)
    panel._pole_wykreslenie.setText("2027-06-30")
    panel._przycisk_wykreslenie.click()
    qtbot.waitUntil(lambda: "Zapisano wykreślenie wspólnika z KRS" in panel._komunikat.text(), timeout=10000)
    qtbot.waitUntil(lambda: panel._wybor_okresu.count() == 1, timeout=10000)


def test_chorobowa_bez_wyboru_odpowiedzi_nie_zapisuje_nie(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    # Pierwsza pozycja listy to „wybierz”: zapis bez wyboru nie wysyła odpowiedzi „nie”.
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik
    _zaloz_okres_do_wykreslenia(qtbot, panel)

    zlecenia: list[object] = []
    monkeypatch.setattr("eliczydlo.gui.polecenia.ustaw_chorobowa_wspolnika", lambda *a, **k: zlecenia.append(k))
    assert panel._wybor_chorobowej.currentData() == ""
    panel._przycisk_chorobowej.click()

    assert panel._komunikat.text() == _ZDANIE_BEZ_ODPOWIEDZI_CHOROBOWEJ
    qtbot.wait(300)
    assert zlecenia == []


def test_udany_zapis_chorobowej_odznacza_potwierdzenia_i_czysci_pola(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Po udanym zapisie odpowiedzi o chorobową oba potwierdzenia są odznaczone, data i wybór puste, więc kolejna
    zmiana nie przejdzie bez nowego potwierdzenia. Zapis idzie przez atrapę usługi, która zwraca tekst wyniku."""
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik
    _zaloz_okres_do_wykreslenia(qtbot, panel)
    monkeypatch.setattr("eliczydlo.gui.polecenia.ustaw_chorobowa_wspolnika", lambda *a, **k: "Odpowiedź zapisana.")
    panel._wybor_chorobowej.setCurrentIndex(1)
    panel._pole_chorobowa_od.setText("2027-03-01")
    panel._potwierdzenie_daty.setChecked(True)
    panel._potwierdzenie_chorobowej.setChecked(True)

    with pomost_zadan.czekaj_na(qtbot, "wspolnik_chorobowa", timeout=10000):
        panel._przycisk_chorobowej.click()

    assert panel._komunikat.text() == "Odpowiedź zapisana."
    assert panel._potwierdzenie_daty.isChecked() is False
    assert panel._potwierdzenie_chorobowej.isChecked() is False
    assert panel._pole_chorobowa_od.text() == ""
    assert panel._wybor_chorobowej.currentData() == ""


def test_usuniecie_okresu_wymaga_potwierdzenia(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik
    _zaloz_okres_do_wykreslenia(qtbot, panel)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    panel._przycisk_usun.click()
    qtbot.wait(300)
    assert _wiersze_okresow(sciezka_bazy) == [("2027-03-01", "2027-06-30")]

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    panel._przycisk_usun.click()
    qtbot.waitUntil(lambda: "Usunięto okres wspólnika" in panel._komunikat.text(), timeout=10000)
    assert _wiersze_okresow(sciezka_bazy) == []


def test_wybor_okresu_wstawia_jego_daty_do_poprawki(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik
    _zaloz_okres_do_wykreslenia(qtbot, panel)

    assert panel._pole_popraw_od.text() == "2027-03-01"
    assert panel._pole_popraw_do.text() == "2027-06-30"

    # Koniec zostaje z wybranego okresu, więc poprawka samego początku nie zamienia zamkniętego okresu w trwający.
    panel._pole_popraw_od.setText("2027-03-02")
    panel._przycisk_popraw.click()
    qtbot.waitUntil(lambda: "Poprawiono okres wspólnika" in panel._komunikat.text(), timeout=10000)
    assert _wiersze_okresow(sciezka_bazy) == [("2027-03-02", "2027-06-30")]


def test_potwierdzenie_korekty_dra_czysci_sie_po_udanym_zapisie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Potwierdzenie korekty DRA dotyczy jednej zmiany. Po udanym wpisie pole wraca do odznaczonego, więc kolejna
    zmiana bez zaznaczenia dostaje odmowę, a nie cichą zgodę na przeliczenie rozliczonych miesięcy.
    MUTACJA-DOWÓD: bez czyszczenia w gałęzi zapisu pole po odpowiedzi nadal pokazuje zaznaczenie."""
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik

    panel._pole_wpis.setText("2027-03-01")
    panel._potwierdzenie_okresu.setChecked(True)
    panel._przycisk_wpis.click()
    qtbot.waitUntil(lambda: "Zapisano wpis wspólnika" in panel._komunikat.text(), timeout=10000)
    assert panel._potwierdzenie_okresu.isChecked() is False


def test_wyczysc_odznacza_wszystkie_trzy_potwierdzenia_poprawki(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Zaznaczone „popraw tytuł od początku”, potwierdzenie korekty DRA i „zgłoszenie nieaktualne” nie mogą
    przejść do innej firmy po `wyczysc()`. Przed poprawką `wyczysc` czyścił pola daty, a trzy pola zaznaczeń
    zostawały zaznaczone, więc poprawka w drugiej firmie szła z cudzą zgodą."""
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_wspolnik
    panel._tytul_od_poczatku.setChecked(True)
    panel._potwierdzenie_tytulu.setChecked(True)
    panel._zgloszenie_nieaktualne.setChecked(True)

    panel.wyczysc()

    assert panel._tytul_od_poczatku.isChecked() is False
    assert panel._potwierdzenie_tytulu.isChecked() is False
    assert panel._zgloszenie_nieaktualne.isChecked() is False
