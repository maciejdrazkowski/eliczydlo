"""Panel „Kartoteka statusu VAT spółki” na ekranie VAT i JPK (tor ksiąg handlowych).

Prawdziwy `WatekBazy` i prawdziwe usługi. Panel tylko pokazuje wynik usługi: zapis z panelu
zakłada ten sam wiersz co CLI `vat-spolki ustal`, a brak kartoteki pokazuje zdanie z usługi.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.dialogi_vat_spolki import PanelKartotekiVatSpolki
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.screens import vat_jpk as ekran_vat_jpk
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import inicjacja
from PySide6.QtWidgets import QWidget
from tests.conftest import NIP_TESTOWY, kontekst_testowy, uzupelnij_braki_konfiguracji


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _podmiot(tmp_path: Path, forma_prawna: str, data_rozpoczecia: date = date(2026, 1, 1)):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("kartoteka statusu VAT: okno"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna=forma_prawna,
    )
    # Nowa firma ma `[dzialalnosc] status_vat = ""` (DO UZUPEŁNIENIA). Odczyt przed uzupełnieniem
    # odmawia, więc test podaje status, jak właściciel po przyjęciu VAT-R.
    uzupelnij_braki_konfiguracji(wynik.plik_config)
    return core_config.wczytaj(sciezka_config=wynik.plik_config), wynik.sciezka_bazy


def _watek(qtbot, cfg, sciezka_bazy: Path, pomost_zadan, zamknij_watek) -> WatekBazy:
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return watek


def _stan() -> StanAplikacji:
    return StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")


def test_spolka_bez_kartoteki_pokazuje_status_z_configu_z_uslugi(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    ekran = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    panel = ekran._panel_vat_spolki

    qtbot.waitUntil(lambda: "więc obowiązuje status z config.toml" in panel._zrodlo.text(), timeout=5000)

    assert not panel.isHidden()
    assert panel._zrodlo.text() == (
        "Status VAT na dziś: niezarejestrowany. Kartoteki statusu VAT spółki na dziś nie ma, "
        "więc obowiązuje status z config.toml ([dzialalnosc] status_vat)."
    )
    assert panel._tabela.rowCount() == 0


def test_spolka_bez_wpisu_vat_dostaje_kartoteke_z_tego_ekranu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Spółka nie ma w menu ekranu „Profile podatkowe”. Przy nieustalonym statusie i braku metody JPK ekran odsyła
    ją do kartoteki statusu VAT spółki, która leży na tym samym ekranie."""
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    ekran = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(), timeout=5000)

    ekran._status_vat = "nieustalony"
    ekran._ustaw_metode(None)

    tekst = ekran._etykieta_status_vat.text()
    assert "Kartoteka statusu VAT spółki nie rozstrzyga metody JPK za wybrany okres" in tekst
    assert "CO UZUPEŁNIĆ: zapisz wpis czynnego podatnika" in tekst
    assert "Popraw wpis od tej daty" in tekst
    assert "Status VAT spółki jest nieustalony" in tekst
    assert "Profile podatkowe" not in tekst and "przekroczenia limitu" not in tekst
    assert "kartoteka statusu VAT spółki" in ekran._przycisk_generuj_v7m.toolTip()


def test_spolka_bez_vat_dostaje_zdanie_o_kartotece_bez_profilu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """VAT nie dotyczy spółki: zdanie wskazuje kartotekę statusu VAT spółki, a profilu podatkowego spółka nie ma.

    MUTACJA-DOWOD: przywrócenie `_NIE_DOTYCZY_HTML` w gałęzi `nie_dotyczy` daje zdanie o profilu i test jest czerwony."""
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    ekran = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(), timeout=5000)

    ekran._ustaw_metode("nie_dotyczy")

    tekst = ekran._etykieta_status_vat.text()
    assert podatki_profil.TEKST_VAT_NIE_DOTYCZY_SPOLKI in tekst
    assert "profil" not in tekst.lower()


def test_zapis_z_panelu_zaklada_ten_sam_wiersz_co_usluga(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKartotekiVatSpolki(cfg, watek)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel._zrodlo.text() != "", timeout=5000)

    panel._pole_od.setText("2027-03-01")
    panel._wybor.setCurrentIndex(panel._wybor.findData("czynny"))
    panel._wybor_jpk.setCurrentIndex(panel._wybor_jpk.findData("miesieczna"))
    panel._wybor_metody.setCurrentIndex(panel._wybor_metody.findData("nie"))
    panel._pole_podstawa.setText("VAT-R przyjęty 20.02.2027")
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._tabela.rowCount() == 1, timeout=5000)

    assert panel._tabela.item(0, 0).text() == "2027-03-01"
    assert panel._tabela.item(0, 1).text() == "nadal"
    assert panel._tabela.item(0, 2).text() == "czynny"
    assert panel._tabela.item(0, 3).text() == "miesięczna"
    assert panel._tabela.item(0, 4).text() == "nie"
    assert panel._wynik.text() == "Zapisano kartotekę statusu VAT spółki nr 1."
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        dane = polecenia.pobierz_kartoteke_vat_spolki(
            cfg, conn, kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test"),
            dzisiaj=date(2027, 3, 10),
        )
    finally:
        conn.close()
    assert dane.wiersze == (("2027-03-01", "nadal", "czynny", "miesięczna", "nie"),)
    assert dane.zrodlo == "Status VAT na dziś: czynny. Źródło: kartoteka statusu VAT spółki."


def test_jdg_nie_pokazuje_panelu_i_nie_czyta_kartoteki(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    cfg, sciezka_bazy = _podmiot(tmp_path, "jdg")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    # Konstruktor sam woła `odswiez()`, więc szpieg stoi PRZED konstrukcją panelu.
    zlecenia = []
    monkeypatch.setattr(watek, "wykonaj", lambda id_zadania, polecenie, *a, **k: zlecenia.append(id_zadania))
    # Panel w pokazanym rodzicu: bez rodzica `isVisible()` byłoby fałszem niezależnie od flagi.
    okno = QWidget()
    qtbot.addWidget(okno)
    panel = PanelKartotekiVatSpolki(cfg, watek, okno)
    okno.show()

    assert zlecenia == []
    assert not panel.isVisible()
    assert panel.isHidden()
    assert panel._zrodlo.text() == ""
    assert panel._tabela.rowCount() == 0


def _kartoteka_zwolniona(cfg) -> None:
    """Wpis od 1 stycznia 2026 r. o statusie „zwolniony”, zapisany usługą jak przez CLI `vat-spolki ustal`."""
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        polecenia.ustal_kartoteke_vat_spolki(
            cfg,
            conn,
            kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test"),
            obowiazuje_od_tekst="2026-01-01",
            status_vat="zwolniony",
            podstawa="zwolnienie z art. 113",
            czestotliwosc_jpk=None,
            metoda_kasowa=None,
        )
    finally:
        conn.close()


def _kartoteka_po_stronie_bazy(cfg):
    conn = sesja_bazy.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        return polecenia.pobierz_kartoteke_vat_spolki(
            cfg,
            conn,
            kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test"),
            dzisiaj=date(2026, 3, 1),
        )
    finally:
        conn.close()


def test_popraw_bez_wyboru_statusu_nie_zmienia_wpisu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Status poprawianego wpisu nie jest wartością startową: bez jawnego wyboru poprawka nie idzie do usługi.
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    _kartoteka_zwolniona(cfg)
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKartotekiVatSpolki(cfg, watek)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel._tabela.rowCount() == 1, timeout=5000)

    panel._pole_od.setText("2026-01-01")
    panel._pole_nowy_od.setText("2026-02-01")
    panel._pole_podstawa.setText("zwolnienie z art. 113")
    panel._pole_powod.setText("przesunięcie początku")
    panel._przycisk_popraw.click()

    assert panel._wybor.currentIndex() == 0
    assert panel._wynik.text().startswith("Wybierz status VAT spółki")
    assert panel._przycisk_popraw.isEnabled()
    assert _kartoteka_po_stronie_bazy(cfg).wiersze == (("2026-01-01", "nadal", "zwolniony", "—", "—"),)


def test_po_zapisie_poprawki_pola_i_wybor_statusu_sa_puste(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKartotekiVatSpolki(cfg, watek)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel._zrodlo.text() != "", timeout=5000)

    panel._pole_od.setText("2027-03-01")
    panel._wybor.setCurrentIndex(panel._wybor.findData("czynny"))
    panel._wybor_jpk.setCurrentIndex(panel._wybor_jpk.findData("miesieczna"))
    panel._wybor_metody.setCurrentIndex(panel._wybor_metody.findData("nie"))
    panel._pole_podstawa.setText("VAT-R przyjęty 20.02.2027")
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._tabela.rowCount() == 1, timeout=5000)

    assert panel._wybor.currentIndex() == 0
    assert panel._wybor_jpk.currentIndex() == 0
    assert panel._wybor_metody.currentIndex() == 0
    assert panel._pole_podstawa.text() == ""
    assert panel._pole_powod.text() == ""
    assert panel._pole_nowy_od.text() == ""


def test_zmiana_podmiotu_czysci_pola_poprawki(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    panel = PanelKartotekiVatSpolki(cfg, watek)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel._zrodlo.text() != "", timeout=5000)

    panel._wybor.setCurrentIndex(panel._wybor.findData("zwolniony"))
    panel._pole_podstawa.setText("zwolnienie z art. 113")
    panel._pole_powod.setText("pomyłka w dacie")
    panel._pole_nowy_od.setText("2027-04-01")
    panel._pole_od.setText("2027-02-01")
    panel._podmiot_zmieniony("222")

    assert panel._wybor.currentIndex() == 0
    assert panel._pole_podstawa.text() == ""
    assert panel._pole_powod.text() == ""
    assert panel._pole_nowy_od.text() == ""
    assert panel._pole_od.text() == date.today().isoformat(), "zmiana podmiotu zostawiła datę od poprzedniej firmy"


def test_selektory_roku_vat_i_podatkow_zaczynaja_sie_od_roku_rozpoczecia_firmy(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    """Firma od 2018 r. z zapamiętanym 2026: selektory roku w VAT i JPK oraz w Podatkach sięgają 2018.

    Dolna granica liczyła się z roku zapamiętanego, więc 2018 i 2019 nie dawały się wybrać.
    MUTACJA: przywróć `dolna_granica_roku(stan.rok_podatkowy)` w ekranach — minimum wraca do 2020 i test pada."""
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo", data_rozpoczecia=date(2018, 3, 1))
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    vat = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(vat)
    podatki = EkranPodatki(cfg, watek, _stan())
    qtbot.addWidget(podatki)

    selektory = (
        vat._selektor_rok_rejestrow,
        vat._selektor_rok_pkpir,
        vat._selektor_rok_st,
        podatki._selektor_rok_pit36l,
    )
    for selektor in selektory:
        assert selektor.minimum() == 2018, "dolna granica nie zna roku rozpoczęcia firmy"
        selektor.setValue(2018)
        assert selektor.value() == 2018


def test_metoda_nieznana_w_oknie_spolki_wskazuje_panel_kartoteki(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """„Generuj JPK” bez metody za okres pokazuje komunikat „Metoda JPK nieznana”, który odsyła do panelu kartoteki
    statusu VAT spółki na tym samym ekranie. Spółka nie ma ekranu „Profile podatkowe”, więc słowo „profil” tu nie wraca.

    MUTACJA-DOWOD: powrót do komunikatu firmy (`profil`) w `_brak_metody_okno` daje tekst z profilem i test jest czerwony."""
    cfg, sciezka_bazy = _podmiot(tmp_path, "sp_zoo")
    watek = _watek(qtbot, cfg, sciezka_bazy, pomost_zadan, zamknij_watek)
    kontener = QWidget()
    qtbot.addWidget(kontener)
    ekran = EkranVatJpk(cfg, watek, _stan(), kontener)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: "Sprawdzanie statusu VAT" not in ekran._etykieta_status_vat.text(), timeout=5000)

    ekran._pole_okres.setText("2026-03")
    ekran._ustaw_metode(None)

    komunikaty = []

    class _PodmienionyQMessageBox:
        @staticmethod
        def warning(rodzic, tytul, tekst):
            komunikaty.append((rodzic, tytul, tekst))

    monkeypatch.setattr(ekran_vat_jpk, "QMessageBox", _PodmienionyQMessageBox)
    ekran._generuj_v7m()

    assert len(komunikaty) == 1
    rodzic, tytul, tekst = komunikaty[0]
    assert rodzic is ekran
    assert tytul == "Metoda JPK nieznana"
    assert "Kartoteka statusu VAT spółki" in tekst
    assert "profil" not in tekst.lower()
