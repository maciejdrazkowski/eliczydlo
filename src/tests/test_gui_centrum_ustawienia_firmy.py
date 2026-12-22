"""Ekran „Centrum systemu > Ustawienia firmy".
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtCore import Qt

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens.centrum_ustawienia_firmy import EkranCentrumUstawieniaFirmy
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import urzedy as podatki_urzedy
from tests.conftest import NIP_TESTOWY


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa Firma",
                "nip": NIP_TESTOWY,
                "regon": "123456789",
                # zdanie o zakresie pól zależy od formy prawnej
                # (`_ZAKRES_POL`), więc ekran jej wymaga.
                "forma_prawna": "jdg",
            },
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "email": ""},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "czynny"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_pola_puste_pokazuja_ze_nie_ustawiono_w_config(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._pola["firma.nazwa"].text() == "Testowa Firma"
    # `firma.adres` puste w config.toml -> pole puste, placeholder mówi
    # wprost "Nie ustawiono w config.toml" (zasada programu, kontrakt
    # "Stan pusty") — NIGDY wartość zastępcza.
    assert ekran._pola["firma.adres"].text() == ""
    assert "Nie ustawiono" in ekran._pola["firma.adres"].placeholderText()


def test_zmiana_pola_bez_potwierdzenia_nic_nie_zapisuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Brak zmian -> `Zapisz zmiany` nie wysyła żadnego polecenia (nie ma
    czego zapisywać)."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    # `QMessageBox.information` (statyczna) jest łapana globalnie przez
    # `zapadka_okien_bledu`.

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._przycisk_zapisz.click()  # brak zmian -> tylko QMessageBox.information

    assert not any(
        id_zadania == "centrum_ustawienia_firmy_zapisz"
        for id_zadania, _ in pomost_zadan.wyniki
    )


def test_zapis_zmiany_zwraca_tekst_do_recznego_wklejenia_bez_dotykania_pliku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Kontrakt: program NIGDY nie zapisuje `config.toml` sam — po
    potwierdzeniu dostaje gotowy tekst do ręcznego wklejenia, a plik
    zostaje nietknięty (precedens `core.sekrety.zaszyfruj_haslo_p12`)."""
    from eliczydlo.gui.screens import centrum_ustawienia_firmy as ekran_modul
    from PySide6.QtWidgets import QDialog

    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._pola["firma.adres"].setText("ul. Testowa 1, 00-001 Warszawa")

    monkeypatch.setattr(
        ekran_modul._PotwierdzZapisDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    wynik_dialogi = []
    monkeypatch.setattr(
        ekran_modul._DoRecznegoWklejeniaDialog,
        "exec",
        lambda self: wynik_dialogi.append(self) or QDialog.DialogCode.Accepted,
    )

    sciezka_config = cfg.katalog_glowny / "config.toml"
    assert not sciezka_config.exists()

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_ZAPISZ, ekran_modul._POL_DANE, timeout=5000
    ):
        ekran._przycisk_zapisz.click()

    assert len(wynik_dialogi) == 1
    # `uslugi.ustawienia._wpis_do_wklejenia` grupuje po SEKCJI TOML
    # (`[firma]` + `adres = "..."`), nie po kluczu `"sekcja.pole"` wprost
    # — tak samo wygląda ręczny wpis do `secrets.toml` w
    # `core.sekrety.zaszyfruj_haslo_p12`.
    tekst = wynik_dialogi[0]._tekst.toPlainText()
    assert "[firma]" in tekst
    assert 'adres = "ul. Testowa 1, 00-001 Warszawa"' in tekst
    # Plik NADAL nie istnieje — usługa zwróciła tekst, nie zapisała pliku.
    assert not sciezka_config.exists()

# --- kod urzędu skarbowego: lista wyboru zamiast wpisywania ---


def test_kod_urzedu_to_lista_z_wykazu(qtbot, watek_gotowy):
    """Pole kodu urzędu to QComboBox z pełnego wykazu XSD plus opcja pusta,
    a nie pole wolnotekstowe (MUTACJA-DOWOD: wycięcie opcji pustej z
    `_zbuduj_combo_kodu_urzedu` zmienia liczbę pozycji o jedną)."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    combo = ekran._combo_kodu_urzedu
    assert combo.count() == len(podatki_urzedy.WYKAZ) + 1
    assert str(combo.itemData(0)) == ""
    assert combo.itemText(0) == "Nie ustawiono w config.toml"
    assert combo.findData("0202") >= 0
    assert combo.currentIndex() == 0


def test_kod_urzedu_z_configu_pojawia_sie_na_liscie(qtbot, tmp_path):
    """Kod ustawiony w config.toml jest WYBRANY na liście po odświeżeniu —
    ekran pokazuje stan configu, nie pierwszą opcję listy."""
    dane = dict(_cfg(tmp_path).dane_surowe)  # type: ignore[attr-defined]
    dane["jpk"] = {"kod_urzedu_skarbowego": "0202"}
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    try:
        ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
        qtbot.addWidget(ekran)
        with qtbot.waitSignal(watek.wynik_gotowy, timeout=5000):
            ekran.odswiez()
        assert ekran._kod_urzedu_nowa() == "0202"
        assert ekran._zmiany() == ()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _ekran_z_kodem_w_configu(qtbot, tmp_path, pomost_zadan, kod: str):
    dane = dict(_cfg(tmp_path).dane_surowe)  # type: ignore[attr-defined]
    dane["jpk"] = {"kod_urzedu_skarbowego": kod}
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


def test_kod_urzedu_z_configu_pojawia_sie_na_liscie(qtbot, tmp_path, pomost_zadan):
    """Kod ustawiony w config.toml jest WYBRANY na liście po odświeżeniu —
    ekran pokazuje stan configu, nie pierwszą opcję listy."""
    _cfg_pom, watek, ekran = _ekran_z_kodem_w_configu(qtbot, tmp_path, pomost_zadan, "0202")
    try:
        with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
            ekran.odswiez()
        assert ekran._kod_urzedu_nowa() == "0202"
        assert ekran._zmiany() == ()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_kod_urzedu_spoza_wykazu_pokazany_z_adnotacja_a_zapis_przechodzi(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Kod podstawiony ręcznie do config.toml, którego wykaz nie zna:
    ekran pokazuje go UCZCIWIE z adnotacją „kod spoza wykazu", wybór
    właściwego kodu buduje ZmianaUstawienia, a zapis PRZECHODZI (usługa
    odmawia tylko kodów SPOZA wykazu; 0202 jest w pliku MF)."""
    from eliczydlo.gui.screens import centrum_ustawienia_firmy as ekran_modul
    from PySide6.QtWidgets import QDialog

    _cfg_pom, watek, ekran = _ekran_z_kodem_w_configu(qtbot, tmp_path, pomost_zadan, "9999")
    try:
        with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
            ekran.odswiez()

        combo = ekran._combo_kodu_urzedu
        assert combo.itemText(combo.currentIndex()).endswith("kod spoza wykazu")
        assert combo.currentData() == "9999"

        ekran._combo_kodu_urzedu.setCurrentIndex(combo.findData("0202"))
        zmiany = ekran._zmiany()
        assert len(zmiany) == 1
        assert zmiany[0].klucz == "jpk.kod_urzedu_skarbowego"
        assert zmiany[0].na_wartosc == "0202"

        monkeypatch.setattr(
            ekran_modul._PotwierdzZapisDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        wynik_dialogi = []
        monkeypatch.setattr(
            ekran_modul._DoRecznegoWklejeniaDialog,
            "exec",
            lambda self: wynik_dialogi.append(self) or QDialog.DialogCode.Accepted,
        )
        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_ZAPISZ, ekran_modul._POL_DANE, timeout=5000
        ):
            ekran._przycisk_zapisz.click()
        assert len(wynik_dialogi) == 1
        assert 'kod_urzedu_skarbowego = "0202"' in wynik_dialogi[0]._tekst.toPlainText()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _teksty_etykiet(okno) -> str:
    from PySide6.QtWidgets import QLabel

    return " ".join(etykieta.text() for etykieta in okno.findChildren(QLabel))


def test_dialog_wklejenia_mowi_ze_wartosc_dziala_od_wklejenia_a_nie_od_daty(qtbot):
    # Data „Obowiązuje od” nie trafia do config.toml: program zmienia wartość od wklejenia i restartu.
    from eliczydlo.gui.screens import centrum_ustawienia_firmy as ekran_modul
    from eliczydlo.uslugi.ustawienia import WynikZapisu, ZmianaUstawienia

    wynik = WynikZapisu(
        zastosowane=(
            ZmianaUstawienia(
                klucz="firma.adres", z_wartosci="", na_wartosc="ul. Testowa 1", obowiazuje_od="2027-01-01"
            ),
        ),
        sciezka_pliku="config.toml",
        do_recznego_wklejenia='[firma]\nadres = "ul. Testowa 1"',
    )
    dialog = ekran_modul._DoRecznegoWklejeniaDialog(wynik)
    qtbot.addWidget(dialog)
    teksty = _teksty_etykiet(dialog)
    assert "od chwili wklejenia" in teksty
    assert "ponownego uruchomienia" in teksty


def test_potwierdzenie_z_data_przyszla_ostrzega_osobno(qtbot):
    from eliczydlo.gui.screens import centrum_ustawienia_firmy as ekran_modul
    from eliczydlo.uslugi.ustawienia import ZmianaUstawienia

    zmiany = (ZmianaUstawienia(klucz="firma.adres", z_wartosci="", na_wartosc="ul. Testowa 1", obowiazuje_od="2999-01-01"),)
    przyszla = ekran_modul._PotwierdzZapisDialog(zmiany, "2999-01-01")
    qtbot.addWidget(przyszla)
    assert "Data w przyszłości" in _teksty_etykiet(przyszla)

    minela = ekran_modul._PotwierdzZapisDialog(zmiany, "2000-01-01")
    qtbot.addWidget(minela)
    assert "Data w przyszłości" not in _teksty_etykiet(minela)
