"""Panel „DRA i RCA płatnika” na ekranie Podatki (okno), obok panelu DRA właściciela.

Prawdziwy `WatekBazy` i prawdziwe usługi. JDG z właścicielem na pełnym ZUS i pracownicą
z zatwierdzoną listą za listopad: sumy policzone ręcznie w `test_zus_kedu_platnika.py`
(IV.37 3686,69, VI.07 898,51, VII.03 291,47, IX.02 4876,67). Wpłata w terminie daje kol. 15
1228,80 (`test_place_wplaty.py`). PESEL właściciela jest zmyślony (dane testowe ZUS) i nie
może trafić do okna. Nkup i kod QR w JDG to odmowa usługi, nic nie zapisują."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_dra_rca import PanelDraRcaPlatnika
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi.place import WynikZasilkuZus
from tests.conftest import czas_pracy_tak, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_gui_podatki_pit36l_xml import _cfg
from tests.test_place_lista import wpis_choroby_na_liscie
from tests.test_zus_kedu_platnika import (
    _anna_zatwierdzona,
    _platnik_21_osob_z_dwunastoma_listami,
    _umowa,
    _wlasciciel_jdg,
    przygotuj_mzp_styczen_2027,
)

PESEL_WLASCICIEL = "75031500005"
OKRES = "2026-12"
PLIK = f"{OKRES}-dra-platnika-kedu.xml"
OKRES_MZP = "2027-01"
WIERSZ_CZ2 = (
    "RCA cz. II (ZUSRCA2, art. 18c ust. 9 pkt 1): przychód za 2026 60000.00 zł, dochód za 2026 60000.00 zł, "
    "forma liniowy, podstawa na 2027 2465.76 zł"
)


def _ekran(qtbot, tmp_path: Path, pomost_zadan, *, z_osobami: bool = True, mzp: bool = False, platnik_21: bool = False):
    cfg = _cfg(tmp_path)
    # Dane osoby fizycznej z `[podatnik]` (DRA bierze je z configu), data zgodna z PESEL-em.
    cfg.dane_surowe["podatnik"].update(imie="Jan", nazwisko="Testowy", data_urodzenia=date(1975, 3, 15))
    # Płatnik DRA musi mieć nazwę skróconą (II.p6) także jako JDG, a zasiłek wypłacany przez płatnika wymaga
    # jawnej decyzji o wynagrodzeniu (V.02). Program tych wartości nie zgaduje, więc fikstura podaje je wprost.
    # Żaden test tego okna nie asertuje kwoty V.02, więc wartość `true` nie zmienia oczekiwań.
    cfg.dane_surowe["zus"] = {"nazwa_skrocona_platnika": "Testowa JDG", "platnik_pobiera_wynagrodzenie": True}
    sciezka_bazy = tmp_path / "test.db"
    # Kopia potwierdzenia leży obok bazy (`cfg.katalog_zalacznikow`), więc konfiguracja zna jej ścieżkę.
    cfg.dane_surowe["sciezki"]["baza_danych"] = str(sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    kontekst = kontekst_testowy("DRA płatnika: dane testowe")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    if mzp:
        przygotuj_mzp_styczen_2027(cfg, conn, kontekst)
    elif platnik_21:
        # Ponad 20 ubezpieczonych: płatnik wypłaca zasiłki, więc wniosek o wyrównanie ma gdzie wejść.
        _platnik_21_osob_z_dwunastoma_listami(cfg, conn, kontekst)
    else:
        _wlasciciel_jdg(conn)
        if z_osobami:
            _anna_zatwierdzona(cfg, conn, kontekst)
    conn.commit()
    conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    return cfg, watek, ekran, sciezka_bazy


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


@pytest.fixture
def bez_okien(monkeypatch):
    """`pokaz_blad_domenowy` otwiera modalne okno — w teście tylko je liczymy."""
    okna: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: okna.append(self.text()) or 0)
    return okna


def _wymog_i_plik(qtbot, panel, okres: str = OKRES) -> None:
    panel._pole_okres.setText(okres)
    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: panel._przycisk.isEnabled(), timeout=10000)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk_zapisu.isEnabled(), timeout=10000)
    panel._przycisk_zapisu.click()
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)


def test_panel_dra_rca_startuje_od_miesiaca_ekranu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Panel otwarty z ekranu dostaje jego miesiąc zamiast miesiąca zegara."""
    cfg, watek, _ekran_, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = PanelDraRcaPlatnika(cfg, watek, miejsce="place", okres="2026-10")
    qtbot.addWidget(panel)

    assert panel._pole_okres.text() == "2026-10"


def test_zmiana_miesiaca_po_podgladzie_wylacza_zapis(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Po podglądzie zmiana miesiąca albo VIII.02 wyłącza „Zapisz plik”: zapis idzie tylko z tym, co pokazano."""
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)
    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: panel._przycisk.isEnabled(), timeout=10000)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk_zapisu.isEnabled(), timeout=10000)

    panel._pole_stanowisk.setText("2")

    assert not panel._przycisk_zapisu.isEnabled()


def test_wymog_i_plik_z_osobami_pokazuja_sumy_i_sha256_bez_peselu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    assert panel._wydruk.isHidden() and not panel._przycisk_odnotuj.isEnabled()

    _wymog_i_plik(qtbot, panel)

    assert "jest wymagana" in panel._wymog.text()
    plik = cfg.sciezka("biezace") / "2026" / "zus" / PLIK
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel._sha256.text() == f"SHA-256: {sha}"
    wydruk = panel._wydruk.toPlainText()
    assert "Składki społeczne (IV.37): 3686.69 zł" in wydruk
    assert "Składka zdrowotna (VI.07): 898.51 zł" in wydruk
    assert "FP, FS i FGŚP (VII.03): 291.47 zł" in wydruk
    # Plik niesie pełne IX.02, a kwota do wpłaty z DRA bez zdrowotnej właściciela (432,54 zł), która ma własną wpłatę.
    assert "IX.02 w pliku KEDU: 4876.67 zł" in wydruk
    assert (
        "Do zapłaty z DRA: 4444.13 zł (IX.02 bez składki zdrowotnej właściciela 432.54 zł, "
        "która ma własną pozycję i wpłatę)"
    ) in wydruk
    assert PESEL_WLASCICIEL not in wydruk and PESEL_WLASCICIEL not in panel._komunikat.text()
    assert panel._przycisk_odnotuj.isEnabled()


def test_data_zlozenia_i_identyfikator_nie_przechodza_do_nowego_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Data złożenia i identyfikator DRA są wpisywane przez człowieka dla konkretnego złożenia. Świeży panel ich nie
    # podpowiada, a zapisany nowy plik ani wyczyszczenie panelu nie zostawiają poprzednich wartości.
    # Dziś: pole daty startuje od dzisiejszej daty, a po zapisie nowego pliku zostają stare wartości.
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    assert panel._pole_zlozono.text() == ""
    assert panel._pole_zlozono.placeholderText() == "RRRR-MM-DD, wymagane"
    assert panel._pole_identyfikator.text() == ""

    panel._pole_zlozono.setText("2026-09-19")
    panel._pole_identyfikator.setText("A1")
    _wymog_i_plik(qtbot, panel)

    assert panel._pole_zlozono.text() == ""
    assert panel._pole_identyfikator.text() == ""

    panel._pole_zlozono.setText("2026-09-19")
    panel._pole_identyfikator.setText("A1")
    panel.wyczysc()
    assert panel._pole_zlozono.text() == ""
    assert panel._pole_identyfikator.text() == ""


def test_zmiana_pracownika_czysci_odpowiedzi_zasilku_poprzedniej_osoby(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Czas pracy i pozostałe odpowiedzi zasiłku dotyczą jednej osoby, więc po zmianie pracownika nie mogą zostać.
    # Dziś: po zmianie czyści się tylko podstawa przejęta, a czas pracy pierwszej osoby zostaje na formularzu.
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan, platnik_21=True)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 2, timeout=10000)

    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_czas_pracy.setText("120 dni")
    panel._zasilek_umowa.setCurrentIndex(2)

    assert panel._zasilek_czas_pracy.text() == ""


def test_odnotowanie_zapisuje_wpis_zus_dra_z_sha256_pliku(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    _wymog_i_plik(qtbot, panel)
    sha = panel.ostatni_plik.sha256

    panel._pole_zlozono.setText("2027-01-15")
    panel._przycisk_odnotuj.click()
    qtbot.waitUntil(lambda: "Odnotowano" in panel._wynik_odnotowania.text(), timeout=10000)

    conn = db.polacz(sciezka_bazy)
    wiersze = conn.execute("SELECT kanal, rodzaj, okres, sha256_pliku FROM zlozenie").fetchall()
    conn.close()
    assert [tuple(w) for w in wiersze] == [("zus_dra", "ZUS DRA", OKRES, sha)]


def test_bez_osob_wymog_mowi_nie_jest_wymagana_i_nie_daje_przycisku_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan, z_osobami=False)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)

    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: "nie jest wymagana" in panel._wymog.text(), timeout=10000)

    assert "brak osób zgłoszonych" in panel._wymog.text()
    assert not panel._przycisk.isEnabled()
    assert panel.ostatni_plik is None


def test_wplata_w_terminie_zapisuje_wplate_i_kol15_w_miesiacu_naleznosci(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)
    panel._pole_data_wplaty.setText("2027-01-20")
    panel._pole_kwota_wplaty.setText("4876,67")

    panel._przycisk_wplaty.click()
    qtbot.waitUntil(lambda: panel._wynik_wplaty.text() != "", timeout=10000)

    assert "nie zapisana" not in panel._wynik_wplaty.text()
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute(
            "SELECT COUNT(*) FROM wplata WHERE rodzaj = ?", (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,)
        ).fetchone()[0]
        kol15 = conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-11'"
        ).fetchall()
    finally:
        conn.close()
    assert liczba == 1
    assert [Decimal(k[0]) for k in kol15] == [Decimal("1228.80")]
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'wplata_zapisana'"
        ).fetchall()
    finally:
        conn.close()
    assert len(wpisy) == 1
    assert '"rodzaj": "skladki_zus_platnika"' in wpisy[0][0]


def test_nkup_w_jdg_pokazuje_odmowe_i_nic_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)

    panel._przycisk_nkup.click()
    qtbot.waitUntil(lambda: "Nkup nie ujęty" in panel._wynik_nkupu.text(), timeout=10000)

    assert "dotyczy spółki" in panel._wynik_nkupu.text()
    assert len(bez_okien) == 1
    conn = db.polacz(sciezka_bazy)
    liczba = conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0]
    conn.close()
    assert liczba == 0


def test_zasilek_zus_w_oknie_zapisuje_wiersz_jak_w_usludze(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Okno woła `dodaj_nieobecnosc_zus_rsa`, tę samą usługę co strona i CLI: jeden wiersz dla Anny
    # (pracownica z zatwierdzonej listy), 2–4.11.2026, kod 313. Parytet z CLI i stroną jest w
    # `test_web_dra_rca_platnika.py`.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-02")
    panel._zasilek_do.setText("2026-11-04")
    panel._zasilek_przyczyna.setCurrentIndex(panel._zasilek_przyczyna.findData("brak"))

    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != "", timeout=10000)

    assert panel._wynik_zasilku.text() == "Dopisano zasiłek ZUS nr 1."
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT kod_swiadczenia, miesiac_naleznosci, okres_od, okres_do FROM nieobecnosc_zus_rsa"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("313", "2026-11", "2026-11-02", "2026-11-04")]


def test_zasilek_312_i_311_art_30a_w_oknie_przez_usluge(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Okno dopisuje 312 dla chorego dziecka do 14 lat przy innych członkach, z odpowiedzią „dziecko do 2 lat: tak”
    # (art. 34 zdanie drugie). Potem 311 z wariantem art. 30a: bez daty wniosku odmowa, z datą wiersz. Wszystko
    # przez `dodaj_nieobecnosc_zus_rsa`, tę samą usługę co CLI i strona.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-02")
    panel._zasilek_do.setText("2026-11-04")
    panel._zasilek_kod.setCurrentIndex(panel._zasilek_kod.findData("312"))
    panel._zasilek_rodzaj.setCurrentIndex(panel._zasilek_rodzaj.findData("chore_dziecko_do_14"))
    panel._zasilek_inni.setCurrentIndex(panel._zasilek_inni.findData(True))
    panel._zasilek_dziecko.setCurrentIndex(panel._zasilek_dziecko.findData(True))

    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != "", timeout=10000)
    assert panel._wynik_zasilku.text() == "Dopisano zasiłek ZUS nr 1."

    # 311 bez pól 312: rodzaj, inni członkowie i wiek dziecka wracają do „nie dotyczy”.
    panel._zasilek_kod.setCurrentIndex(panel._zasilek_kod.findData("311"))
    panel._zasilek_rodzaj.setCurrentIndex(0)
    panel._zasilek_inni.setCurrentIndex(0)
    panel._zasilek_dziecko.setCurrentIndex(0)
    panel._zasilek_wariant.setCurrentIndex(panel._zasilek_wariant.findData("art_30a"))
    panel._zasilek_od.setText("2026-11-10")
    panel._zasilek_do.setText("2026-11-11")
    # Bez daty porodu program nie liczy terminu z art. 30a ust. 1 i odmawia.
    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != przed, timeout=10000)
    assert "wymaga daty porodu" in panel._wynik_zasilku.text()

    # Z datą porodu, bez daty wniosku: odmowa z nazwanym oświadczeniem.
    panel._zasilek_porod.setText("2026-10-20")
    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != przed, timeout=10000)
    assert "wniosek z art. 30a złożony w terminie" in panel._wynik_zasilku.text()

    # Wniosek 11.11.2026 to 22. dzień po porodzie 20.10.2026: po terminie, bez wiersza.
    panel._zasilek_wniosek30a.setText("2026-11-11")
    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != przed, timeout=10000)
    assert "jest po terminie" in panel._wynik_zasilku.text()

    panel._zasilek_wniosek30a.setText("2026-10-30")
    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() == "Dopisano zasiłek ZUS nr 2.", timeout=10000)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT kod_swiadczenia, rodzaj_opieki, dziecko_do_2_lat, wariant_wniosku, wniosek_30a_data, data_porodu "
            "FROM nieobecnosc_zus_rsa ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [
        ("312", "chore_dziecko_do_14", 1, None, None, None),
        ("311", None, None, "art_30a", "2026-10-30", "2026-10-20"),
    ]


def test_usuniecie_zasilku_w_oknie_z_listy_nieobecnosci_dra(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Zasiłek dopisany w oknie wchodzi do listy nieobecności DRA za grudzień (miesiąc choroby). Usunięcie
    # zaznaczonego wiersza idzie tą samą usługą co `place zasilek-zus usun`: wiersz w ZUSRSA znika.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-12")
    panel._zasilek_od.setText("2026-12-02")
    panel._zasilek_do.setText("2026-12-04")
    panel._zasilek_przyczyna.setCurrentIndex(panel._zasilek_przyczyna.findData("brak"))
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != "", timeout=10000)

    panel._pole_okres.setText("2026-12")
    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: panel._tabela_nieobecnosci.rowCount() == 1, timeout=10000)
    panel._tabela_nieobecnosci.selectRow(0)
    assert panel._przycisk_usun_nieobecnosc.isEnabled()

    panel._przycisk_usun_nieobecnosc.click()
    qtbot.waitUntil(lambda: panel._wynik_nieobecnosci.text() != "", timeout=10000)

    assert panel._wynik_nieobecnosci.text().startswith("Usunięto nieobecność: ")
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def _wiersz_z_tekstem(tabela, tekst: str) -> int:
    """Numer wiersza, w którego opisie jest `tekst`. Szukanie po treści, a nie po numerze wiersza, bo kolejność zależy od miesięcy."""
    wiersze = [r for r in range(tabela.rowCount()) if tekst in tabela.item(r, 3).text()]
    assert len(wiersze) == 1, f"wierszy z {tekst!r}: {len(wiersze)}"
    return wiersze[0]


def test_wniosek_bez_311_w_oknie_zlozenie_odmowa_i_cofniecie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Okno składa wniosek o wyrównanie bez wpisu 311 tą samą usługą co CLI i strona. Komunikat mówi, że DRA za wypłatę
    # nie powstanie. Wniosek jest w nieobecnościach DRA za 2027-01 z kwotą 266,06 (4314,50 × 10 × 0,185 / 30).
    # 311 dopisany po wniosku w tym samym pierwszym roku odmawia z drogą, a „Cofnij” zdejmuje wyrównanie z zasiłku.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan, platnik_21=True)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._pole_okres.setText("2027-01")
    # Pierwsza umowa z `_platnik_21_osob_z_dwunastoma_listami` to ta, która ma wynagrodzenie w 12 miesiącach przed listopadem.
    conn = db.polacz(sciezka_bazy)
    try:
        pierwsza_umowa = conn.execute("SELECT MIN(id) FROM umowa_placowa").fetchone()[0]
    finally:
        conn.close()
    panel._zasilek_umowa.setCurrentIndex(panel._zasilek_umowa.findData(pierwsza_umowa))
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_kod.setCurrentIndex(panel._zasilek_kod.findData("311"))
    panel._zasilek_wariant.setCurrentIndex(panel._zasilek_wariant.findData("art_30a"))
    # Zasiłek z podstawy wymaga odpowiedzi za 12 miesięcy przed 2026-11 (commit a209aae56): bez nich odmowa.
    panel._zasilek_czas_pracy.setText(czas_pracy_tak("2026-11"))
    panel._zasilek_od.setText("2026-11-01")
    panel._zasilek_do.setText("2026-11-10")
    panel._zasilek_porod.setText("2025-11-20")
    panel._zasilek_wniosek30a.setText("2025-11-25")
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != "", timeout=10000)
    assert panel._wynik_zasilku.text() == "Dopisano zasiłek ZUS nr 1."

    # Wniosek ma własny miesiąc: pole zasiłku zostaje na listopadzie, a wyrównanie wchodzi na listę za grudzień.
    panel._wniosek_miesiac.setText("2026-12")
    panel._wniosek_porod.setText("2025-11-20")
    panel._przycisk_wniosku.click()
    qtbot.waitUntil(lambda: panel._wynik_wniosku.text() != "", timeout=10000)
    assert "Złożono wniosek o wyrównanie do 100 % nr 1 na listę za 2026-12." in panel._wynik_wniosku.text()
    assert "Pliku DRA za miesiąc wypłaty tej listy program nie zbuduje" in panel._wynik_wniosku.text()
    qtbot.waitUntil(lambda: panel._tabela_nieobecnosci.rowCount() == 2, timeout=10000)
    wiersz_wniosku = _wiersz_z_tekstem(panel._tabela_nieobecnosci, "wniosek nr 1")
    assert "266,06 zł" in panel._tabela_nieobecnosci.item(wiersz_wniosku, 3).text()

    # 311 za 15–16.11.2026, dopisany po wniosku: odmowa z drogą, wiersza nie ma.
    panel._zasilek_od.setText("2026-11-15")
    panel._zasilek_do.setText("2026-11-16")
    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != przed, timeout=10000)
    assert "cofnij wniosek nr 1" in panel._wynik_zasilku.text()

    panel._tabela_nieobecnosci.selectRow(_wiersz_z_tekstem(panel._tabela_nieobecnosci, "wniosek nr 1"))
    assert panel._przycisk_usun_nieobecnosc.isEnabled()
    panel._przycisk_usun_nieobecnosc.click()
    qtbot.waitUntil(lambda: panel._wynik_nieobecnosci.text() != "", timeout=10000)
    assert panel._wynik_nieobecnosci.text().startswith("Cofnięto wniosek: ")

    conn = db.polacz(sciezka_bazy)
    try:
        wnioski = conn.execute("SELECT COUNT(*) FROM wniosek_wyrownania_macierzynskiego").fetchone()[0]
        zasilki = conn.execute(
            "SELECT COUNT(*), MAX(wyrownanie_macierzynskiego) FROM nieobecnosc_zus_rsa WHERE okres_od = '2026-11-01'"
        ).fetchone()
    finally:
        conn.close()
    assert wnioski == 0
    assert zasilki == (1, None)


def test_zasilek_319_pola_art_31_w_oknie_przez_usluge(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Okno dla 319 bez pól art. 31 ust. 3f-4a odmawia bez wiersza; z dniami w części drugiego rodzica, wymiarem pracy
    # i odpowiedzią o brak wykorzystania urlopu zapisuje wiersz. Wszystko przez `dodaj_nieobecnosc_zus_rsa`.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-01")
    panel._zasilek_do.setText("2026-11-30")
    panel._zasilek_kod.setCurrentIndex(panel._zasilek_kod.findData("319"))
    panel._zasilek_wariant.setCurrentIndex(panel._zasilek_wariant.findData("standard"))

    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != przed, timeout=10000)
    assert "liczby dni przypadających na część drugiego rodzica" in panel._wynik_zasilku.text()

    panel._zasilek_dni_czesci.setText("30")
    panel._zasilek_wymiar.setText("0")
    panel._zasilek_nie_wykorzystano.setCurrentIndex(panel._zasilek_nie_wykorzystano.findData(False))
    przed = panel._wynik_zasilku.text()
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != przed, timeout=10000)
    assert panel._wynik_zasilku.text() == "Dopisano zasiłek ZUS nr 1."

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT kod_swiadczenia, dni_czesci_drugiego_rodzica, wymiar_pracy, nie_wykorzystano_urlopu_rodzicielskiego "
            "FROM nieobecnosc_zus_rsa ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert wiersze == [("319", 30, "0", 0)]


def test_zasilek_w_oknie_odswieza_liste_bez_sprawdz_wymog(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Dopisany zasiłek pojawia się na liście nieobecności DRA sam, bez „Sprawdź wymóg DRA i RCA”.
    _cfg_, watek, ekran, _sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    # Zasiłek z ZUS należy do DRA za miesiąc choroby, więc panel stoi na listopadzie.
    panel._pole_okres.setText("2026-11")
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-02")
    panel._zasilek_do.setText("2026-11-04")
    panel._zasilek_przyczyna.setCurrentIndex(panel._zasilek_przyczyna.findData("brak"))

    panel._przycisk_zasilku.click()

    qtbot.waitUntil(lambda: panel._tabela_nieobecnosci.rowCount() == 1, timeout=10000)
    assert panel._nieobecnosci[0].kod == "313"


def test_miesiac_zasilku_i_miesiac_wniosku_po_sprawdzeniu_wymogu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # DRA za grudzień niesie chorobę z grudnia, a listę za listopad (wypłata 10.12.2026), więc pola dostają różne miesiące.
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)

    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: panel._przycisk.isEnabled(), timeout=10000)

    assert panel._zasilek_miesiac.text() == "2026-12"
    assert panel._wniosek_miesiac.text() == "2026-11"


def test_zasilek_po_zlozonej_dra_pokazuje_korekte_a_usuniecie_kaze_sprawdzic(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # DRA za listopad złożona, jej pliku program nie ma. Dopisany potem zasiłek mówi, co skorygować, a jego usunięcie
    # każe sprawdzić złożoną deklarację w ePłatniku.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_zlozenia.odnotuj(
            conn, kontekst=kontekst_testowy("DRA za listopad złożona"), kanal=uslugi_zus.KANAL_ZLOZENIA,
            rodzaj=uslugi_zus.RODZAJ_ZLOZENIA, zlozono="2026-12-14", okres="2026-11",
        )
        conn.commit()
    finally:
        conn.close()
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._pole_okres.setText("2026-11")
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-02")
    panel._zasilek_do.setText("2026-11-04")
    panel._zasilek_przyczyna.setCurrentIndex(panel._zasilek_przyczyna.findData("brak"))

    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: "KOREKTA: " in panel._wynik_zasilku.text(), timeout=10000)
    assert panel._wynik_zasilku.text().startswith("Dopisano zasiłek ZUS nr 1. KOREKTA: ")
    assert "sprawdź w ePłatniku, czy RSA za 2026-11 ma ten zasiłek" in panel._wynik_zasilku.text()

    qtbot.waitUntil(lambda: panel._tabela_nieobecnosci.rowCount() == 1, timeout=10000)
    panel._tabela_nieobecnosci.selectRow(0)
    panel._przycisk_usun_nieobecnosc.click()
    qtbot.waitUntil(lambda: panel._wynik_nieobecnosci.text().startswith("Usunięto nieobecność: "), timeout=10000)
    assert "Złożona DRA za 2026-11 nie ma pliku na dysku: sprawdź w ePłatniku" in panel._wynik_nieobecnosci.text()
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0
    finally:
        conn.close()


def test_331_dodana_na_liscie_widna_w_panelu_po_pokazaniu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # 331 wpisuje ekran listy płac (inna usługa, inny widok). Test pokazuje panel z pustą listą i czeka
    # na jej wczytanie z wątku bazy, dopiero potem ukrywa panel i dopisuje 331. Po ponownym pokazaniu panelu
    # DRA lista czyta się od nowa: wpis jest bez klikania „Sprawdź wymóg”. Gdyby odczyt przy pokazaniu
    # został jednorazowy, wiersz by nie pojawił się i test by padł.
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan, z_osobami=False)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)
    with pomost_zadan.czekaj_na(qtbot, panel._id("dra_rca_nieobecnosci"), timeout=10000):
        ekran.show()
    assert panel._tabela_nieobecnosci.rowCount() == 0
    panel.hide()

    kontekst = kontekst_testowy("DRA: 331 na liście, okno")
    conn = db.polacz(sciezka_bazy)
    try:
        anna = _umowa(cfg, conn, kontekst, imie="Anna", nazwisko="Testowa", obowiazuje_od_tekst="2025-01-01")
        wpis_choroby_na_liscie(cfg, conn, kontekst, anna)
        conn.commit()
    finally:
        conn.close()

    panel.show()

    qtbot.waitUntil(lambda: panel._tabela_nieobecnosci.rowCount() == 1, timeout=10000)


def test_wplata_w_oknie_z_potwierdzeniem_zapisuje_dokument_i_uwagi(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    potwierdzenie = tmp_path / "przelew.pdf"
    potwierdzenie.write_bytes(b"%PDF-1.4\nprzelew 20.01\n")
    panel._pole_okres.setText(OKRES)
    panel._pole_data_wplaty.setText("2027-01-20")
    panel._pole_kwota_wplaty.setText("4876,67")
    panel._pole_uwagi_wplaty.setText("przelew 20.01")
    panel._pole_plik_wplaty.setText(str(potwierdzenie))

    panel._przycisk_wplaty.click()
    qtbot.waitUntil(lambda: panel._wynik_wplaty.text() != "", timeout=10000)

    assert "nie zapisana" not in panel._wynik_wplaty.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT w.uwagi, d.sciezka FROM wplata AS w JOIN dokument AS d ON d.id = w.dokument_id "
            "WHERE w.rodzaj = ?",
            (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,),
        ).fetchone()
    finally:
        conn.close()
    assert wiersz is not None
    assert wiersz[0] == "przelew 20.01"
    assert Path(wiersz[1]).read_bytes() == potwierdzenie.read_bytes()


def test_jdg_mzp_styczen_2027_okno_pokazuje_wiersz_rca_cz2(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan, mzp=True)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    _wymog_i_plik(qtbot, panel, OKRES_MZP)

    plik = cfg.sciezka("biezace") / "2027" / "zus" / f"{OKRES_MZP}-dra-platnika-kedu.xml"
    assert b"<ZUSRCA2" in plik.read_bytes()
    wydruk = panel._wydruk.toPlainText()
    assert WIERSZ_CZ2 in wydruk
    assert PESEL_WLASCICIEL not in wydruk


def test_ujecie_reczne_widac_na_swiezym_panelu_i_zapisuje_znacznik(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Wynagrodzenie z wcześniejszej sesji czeka w Skrzynce, a w tej sesji pliku DRA nie ma. Przycisk ujęcia
    # ręcznego ma być widoczny na świeżym panelu i zapisać znacznik `ujete_recznie_ts`.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('zus_dra', 'ZUS DRA', ?, '2027-01-15', 'przyjete', 'recznie')",
            (OKRES,),
        )
        zlozenie_id = conn.execute("SELECT id FROM zlozenie").fetchone()[0]
        conn.execute(
            "INSERT INTO wynagrodzenie_platnika_dra (okres, zlozenie_id, kwota, data_zdarzenia, przyczyna_braku) "
            "VALUES (?, ?, '0.35', '2027-01-15', 'miesiąc zamknięty')",
            (OKRES, zlozenie_id),
        )
        conn.commit()
    finally:
        conn.close()

    assert panel._przycisk_ujeto.isVisibleTo(panel)
    panel._pole_okres.setText(OKRES)
    panel._przycisk_ujeto.click()
    qtbot.waitUntil(lambda: panel._wynik_ujeto.text() != "", timeout=10000)

    assert "oznaczone jako ujęte ręcznie" in panel._wynik_ujeto.text()
    conn = db.polacz(sciezka_bazy)
    try:
        ujeto = conn.execute("SELECT ujete_recznie_ts FROM wynagrodzenie_platnika_dra").fetchone()[0]
        dziennik = conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wynagrodzenie_platnika_ujeto_recznie'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert ujeto is not None and dziennik == 1


def test_wyczysc_zdejmuje_wynik_ujecia_i_wlacza_przycisk(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Po przejściu na inny podmiot komunikat ujęcia poprzedniej firmy nie zostaje na panelu.
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._przycisk_ujeto.setEnabled(False)
    panel._wynik_ujeto.setText("Wynagrodzenie firmy A oznaczone jako ujęte ręcznie")

    panel.wyczysc()

    assert panel._wynik_ujeto.text() == ""
    assert panel._przycisk_ujeto.isEnabled()


def _podmien_regule(monkeypatch, klucz: str, wartosc: Decimal) -> None:
    nowe = tuple(replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)


def test_zasilek_30a_i_miesiace_podstawy_w_panelu_z_rejestru(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    _podmien_regule(monkeypatch, rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A, Decimal("0.8"))
    _podmien_regule(monkeypatch, rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, Decimal("6"))
    _cfg_okna, watek, ekran, _sciezka = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    indeks_30a = panel._zasilek_wariant.findData("art_30a")
    assert panel._zasilek_wariant.itemText(indeks_30a) == "wniosek art. 30a: 80 %"
    assert panel._zasilek_czas_pracy.placeholderText().startswith("6 miesięcy:")


def test_data_wplaty_zaczyna_pusta_a_nie_dzisiejsza(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Przed poprawką pole daty wpłaty wpisywało `date.today()` przy budowie okna. Przelew z 20.01 wpisany
    bez poprawienia daty dawałby spóźnienie i zły miesiąc kol. 15, więc pole zaczyna puste."""
    _cfg_, watek, ekran, _sciezka = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    assert ekran.panel_dra_rca._pole_data_wplaty.text() == ""


def test_po_udanej_wplacie_kwota_znika_i_drugi_klik_jest_odmowa(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    """Wpłata 4876,67 zł zapisana raz. Kwota znika z pola, więc drugi klik bez wpisanej kwoty to odmowa
    (`parsuj_kwote` odrzuca puste pole). Ręcznie: jeden wiersz wpłaty o kwocie 4876,67, zero drugiego."""
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)
    panel._pole_data_wplaty.setText("2027-01-20")
    panel._pole_kwota_wplaty.setText("4876,67")

    panel._przycisk_wplaty.click()
    qtbot.waitUntil(lambda: panel._wynik_wplaty.text() != "", timeout=10000)
    assert "nie zapisana" not in panel._wynik_wplaty.text()
    assert panel._pole_kwota_wplaty.text() == ""

    panel._przycisk_wplaty.click()
    qtbot.waitUntil(lambda: "nie zapisana" in panel._wynik_wplaty.text(), timeout=10000)

    conn = db.polacz(sciezka_bazy)
    try:
        kwoty = conn.execute(
            "SELECT kwota FROM wplata WHERE rodzaj = ?",
            (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,),
        ).fetchall()
    finally:
        conn.close()
    assert [Decimal(k[0]) for k in kwoty] == [Decimal("4876.67")]


def test_zasilek_z_ostrzezeniem_o_pliku_dra_zostaje_w_etykiecie_okna(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    # Zasiłek zapisany w bazie, a plik DRA nie zmienił nazwy: okno pokazuje zapis i ostrzeżenie w tej samej etykiecie,
    # a nie samo potwierdzenie. Atrapa zwraca to, co usługa, czyli `WynikZasilkuZus` z `uwagi`.
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    ostrzezenie = "Zmiana jest zapisana w bazie, ale nie udało się zmienić nazwy pliku DRA 2026-12-dra.xml."

    def dopisz_zasilek(cfg, conn, *, kontekst, **argumenty):
        return WynikZasilkuZus(id=7, uwagi=(ostrzezenie,))

    monkeypatch.setattr(polecenia, "dodaj_nieobecnosc_zus_rsa", dopisz_zasilek)

    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-12")
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text().startswith("Dopisano"), timeout=10000)
    assert "Dopisano zasiłek ZUS nr 7." in panel._wynik_zasilku.text()
    assert ostrzezenie in panel._wynik_zasilku.text()


def test_podstawa_przejeta_znika_po_dopisaniu_i_po_zmianie_pracownika(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Podstawa przejęta od płatnika (art. 31 kontynuacja bez zapisanej podstawy) dotyczy jednej niezdolności jednej
    osoby. Po dopisaniu zasiłku i po wyborze innego pracownika pole jest puste, więc kolejny zasiłek nie dostaje cudzej
    kwoty. Dopisanie idzie na atrapie usługi: test sprawdza pole okna i argument, a nie wyliczenie zasiłku."""
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)

    przekazane: list[str | None] = []

    def dopisz_zasilek(cfg, conn, *, kontekst, **argumenty):
        przekazane.append(argumenty["podstawa_przejeta_tekst"])
        return WynikZasilkuZus(id=7)

    monkeypatch.setattr(polecenia, "dodaj_nieobecnosc_zus_rsa", dopisz_zasilek)

    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-12")
    panel._zasilek_podstawa_przejeta.setText("5500,00")
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text().startswith("Dopisano"), timeout=10000)
    assert przekazane == ["5500,00"]
    assert panel._zasilek_podstawa_przejeta.text() == ""

    panel._zasilek_podstawa_przejeta.setText("4000,00")
    panel._zasilek_umowa.setCurrentIndex(0)
    assert panel._zasilek_podstawa_przejeta.text() == ""
