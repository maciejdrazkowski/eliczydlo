"""Ekran „Kartoteki — Osoby i umowy" na prawdziwym `WatekBazy`.

Odczyty idą przez watek roboczy, więc ten test łapie też zły podpis adaptera
(worker woła każdy adapter jako `(cfg, conn, *args, kontekst=…)`). Dane
zasiane są przez usługę `uslugi.place`, nie wprost SQL-em: ekran ma pokazać to,
co zapisała usługa.

Tor OBA: spółka i jednoosobowa działalność. Powołanie członka zarządu dla JDG
odmawia usługa; ekran pokazuje tę odmowę, nie ją obchodzi."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fractions import Fraction

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_ubezpieczenie import (
    PodstawaEtatuDialog,
    PoprawOsobeDialog,
    PoprawPodstaweEtatuDialog,
    UsunPodstaweEtatuDialog,
    ZamknijPodstaweEtatuDialog,
)
from eliczydlo.gui.screens import kartoteka_placowa as modul_ekranu
from eliczydlo.gui.screens.kartoteka_placowa import (
    EkranKartotekaPlacowa,
    _DodajStopeDialog,
    _StatusOsobyDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.place import pfron as place_pfron
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi.place import PODPOWIEDZ_ZRODLA_STOPY
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.dane_zgloszenia import DANE_OSOBY

PESEL_PRACOWNIKA = "90010100009"
# Zleceniobiorca w testach korekty z kwotą należności; 2005-06-15, poprawna suma kontrolna.
PESEL_ZLECENIOBIORCY = "05261500209"


def _cfg(tmp_path, forma: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _zasiej_umowe_pracownika(cfg: Konfiguracja, sciezka_bazy) -> None:
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNIKA,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )
    conn.close()


@pytest.fixture
def watek_z_umowa(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path, "sp_zoo")
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _czekaj_na_odczyt(qtbot, ekran: EkranKartotekaPlacowa) -> None:
    qtbot.waitUntil(lambda: not ekran._oczekiwane, timeout=5000)


def _teksty_tabeli(tabela) -> list[str]:
    return [
        tabela.item(i, k).text()
        for i in range(tabela.rowCount())
        for k in range(tabela.columnCount())
        if tabela.item(i, k) is not None
    ]


def test_okno_pokazuje_umowe_z_zamaskowanym_pesel(qtbot, watek_z_umowa):
    cfg, watek, _sciezka = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    assert ekran._tabela_umow.rowCount() == 1
    assert ekran._tabela_umow.item(0, 0).text() == "Anna Testowa"
    assert ekran._tabela_umow.item(0, 1).text() == "900101•••••"
    assert ekran._tabela_umow.item(0, 3).text() == "1/1"
    assert ekran._tabela_umow.item(0, 6).text() == "011000"
    # Zakres składek z bazy, w kolejności alfabetycznej (`ORDER BY skladka`).
    assert (
        ekran._tabela_umow.item(0, 7).text()
        == "chorobowe, emerytalne, rentowe, wypadkowe, zdrowotne"
    )
    # PESEL w całości nie trafia do żadnej komórki tabeli.
    assert all(PESEL_PRACOWNIKA not in komorka for komorka in _teksty_tabeli(ekran._tabela_umow))
    assert ekran._werdykt_umow.text() == ""
    # Do dziewięciu ubezpieczonych stopa jest z rozporządzenia: werdykt to komunikat z usługi, nie pusta ramka.
    assert ekran._tabela_stop.rowCount() == 0
    assert "Do dziewięciu ubezpieczonych stopa wypadkowa to 1,67 %" in ekran._werdykt_stop.text()


def test_zakonczona_umowa_nie_ma_zakoncz_w_selekcji(qtbot, watek_z_umowa):
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    ekran._tabela_umow.selectRow(0)
    assert ekran._przycisk_zakoncz.isEnabled()

    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    polecenia.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst_testowy(), umowa_id=umowa_id, obowiazuje_do_tekst="2026-06-30"
    )
    conn.close()

    ekran._pokaz()
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    assert not ekran._przycisk_zakoncz.isEnabled()
    assert ekran._tabela_umow.item(0, 5).text() == "2026-06-30"


def _monkeypatch_dialog(monkeypatch, klasa, *, wynik: QDialog.DialogCode, **pola):
    """Podmienia `exec` dialogu i jego gettery (wzorzec z
    `test_gui_profile_ubezpieczeniowe.py`): okna modalnego `qtbot` nie obsłuży,
    więc test ustala wynik i dane tak, jakby formularz został zatwierdzony."""
    monkeypatch.setattr(klasa, "exec", lambda self: wynik)
    for nazwa, wartosc in pola.items():
        monkeypatch.setattr(klasa, nazwa, lambda self, w=wartosc: w)


_DANE_POWOLANIA = {
    "imie": "Piotr",
    "nazwisko": "Zarzadowy",
    "pesel": PESEL_PRACOWNIKA,
    "rodzaj": "powolanie",
    "obowiazuje_od_tekst": "2026-01-01",
    "obowiazuje_do_tekst": None,
    "wynagradzany": True,
    "kod_tytulu": "225000",
    "kup": "podstawowe",
    "pit2": True,
    "zarzad_inny_platnik": False,
    "ppk": "nie_uczestniczy",
    "dobrowolne_chorobowe": False,
    "oswiadczenie": None,
    "oswiadczenie_data_tekst": None,
}


def _wypelnij_umowe_w_oknie(monkeypatch) -> None:
    """Formularz „Dodaj umowę” z wpisanymi widżetami i „Ok”: `exec` zastępuje klik, a `dane()` zbiera to,
    co wpisano, w tym datę rezygnacji z PPK, tak jak przy prawdziwym zatwierdzeniu."""

    def wypelnij_i_zatwierdz(self):
        self._imie.setText("Anna")
        self._nazwisko.setText("Testowa")
        self._pesel.setText(PESEL_PRACOWNIKA)
        self._od.setText("2026-01-01")
        self._rodzaj.setCurrentIndex(self._rodzaj.findData("umowa_o_prace"))
        self._odplatnosc.setCurrentIndex(self._odplatnosc.findData("tak"))
        self._kod.setCurrentIndex(self._kod.findData("011000"))
        self._kup.setCurrentIndex(self._kup.findData("podstawowe"))
        self._wymiar.setText("1/1")
        self._pit2.setCurrentIndex(self._pit2.findData("tak"))
        self._pit2_platnikow.setCurrentIndex(self._pit2_platnikow.findData("1"))
        self._wniosek_31c.setCurrentIndex(self._wniosek_31c.findData("nie"))
        self._ppk.setCurrentIndex(self._ppk.findData("nie_uczestniczy"))
        self._ppk_rezygnacja.setText("2026-06-30")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._DodajUmoweDialog, "exec", wypelnij_i_zatwierdz)


def test_dialog_umowy_przekazuje_odpowiedz_o_dziele_tak_nie_i_brak(qtbot):
    """Pole „Dzieło na rzecz własnego pracodawcy” idzie do usługi jako tak/nie, a brak wyboru jako None."""
    dialog = modul_ekranu._DodajUmoweDialog()
    qtbot.addWidget(dialog)
    # `dane()` działa dopiero po wpisaniu PIT-2 i art. 31c (pusty wybór jest odmową przy OK, nie wartością domyślną).
    dialog._pit2_platnikow.setCurrentIndex(dialog._pit2_platnikow.findData("1"))
    dialog._wniosek_31c.setCurrentIndex(dialog._wniosek_31c.findData("nie"))
    assert dialog.dane()["dzielo_na_rzecz_pracodawcy"] is None
    dialog._dzielo_na_rzecz.setCurrentIndex(dialog._dzielo_na_rzecz.findData("tak"))
    assert dialog.dane()["dzielo_na_rzecz_pracodawcy"] is True
    dialog._dzielo_na_rzecz.setCurrentIndex(dialog._dzielo_na_rzecz.findData("nie"))
    assert dialog.dane()["dzielo_na_rzecz_pracodawcy"] is False


def test_dialog_umowy_nie_przyjmuje_pustej_liczby_platnikow_ani_wniosku(qtbot, monkeypatch):
    """Puste „— wybierz —” przy PIT-2 i art. 31c to odmowa przy OK z nazwą pola, a nie cicha jedynka/„nie”.
    Bez poprawki dialog przechodzi do zapisu z wartością domyślną."""
    from PySide6.QtWidgets import QMessageBox

    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    dialog = modul_ekranu._DodajUmoweDialog()
    qtbot.addWidget(dialog)

    dialog._sprobuj_zaakceptowac()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "PIT-2: liczba płatników" in ostrzezenia[0]
    assert "wniosek o niepobieranie zaliczek (art. 31c)" in ostrzezenia[0]


def test_dialog_stopy_ma_podpowiedz_zrodla_z_uslugi(qtbot):
    """Podpowiedź źródła stopy w oknie jest ta sama, którą usługa pokazuje w CLI
    (art. 28 ust. 1 ustawy wypadkowej dla płatnika do 9 ubezpieczonych albo
    informacja ZUS od 10)."""
    dialog = _DodajStopeDialog(zakres="od 0,40 do 8,12 %")
    qtbot.addWidget(dialog)
    assert dialog._podstawa.placeholderText() == PODPOWIEDZ_ZRODLA_STOPY
    assert dialog._stopa.placeholderText() == "od 0,40 do 8,12 %"


def test_powolanie_z_okna_w_jednoosobowej_dzialalnosci_to_odmowa_bez_wiersza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Powołanie dodane Z OKNA na JDG kończy się odmową usługi pokazaną na ekranie
    i nie zostawia żadnego wiersza w kartotece."""
    cfg = _cfg(tmp_path, "jdg")
    sciezka_bazy = tmp_path / "test.db"
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranKartotekaPlacowa(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)

        odmowy: list[BaseException] = []
        monkeypatch.setattr(
            modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
        )
        _monkeypatch_dialog(
            monkeypatch,
            modul_ekranu._DodajUmoweDialog,
            wynik=QDialog.DialogCode.Accepted,
            dane=_DANE_POWOLANIA,
        )

        ekran._dodaj_umowe()
        qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

        assert "jednoosobowej działalności" in str(odmowy[0])
        assert ekran._tabela_umow.rowCount() == 0
        conn = db.polacz(sciezka_bazy)
        try:
            assert conn.execute("SELECT count(*) FROM umowa_placowa").fetchone()[0] == 0
        finally:
            conn.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_formularz_zapisuje_date_rezygnacji_z_ppk(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Pole „Data rezygnacji z PPK" w formularzu trafia do usługi i zostaje w bazie przy PPK „nie uczestniczy"."""
    cfg = _cfg(tmp_path, "sp_zoo")
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranKartotekaPlacowa(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        _wypelnij_umowe_w_oknie(monkeypatch)

        ekran._dodaj_umowe()

        def zapisane() -> list[tuple[object, ...]]:
            baza = db.polacz(sciezka_bazy)
            try:
                return baza.execute("SELECT ppk, ppk_rezygnacja FROM umowa_placowa").fetchall()
            finally:
                baza.close()

        qtbot.waitUntil(lambda: bool(zapisane()), timeout=5000)
        assert zapisane() == [("nie_uczestniczy", "2026-06-30")]
    finally:
        watek.zatrzymaj()
        watek.wait()


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_okno_pokazuje_umowy_na_obu_formach(qtbot, tmp_path, pomost_zadan, forma):
    cfg = _cfg(tmp_path, forma)
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranKartotekaPlacowa(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        assert ekran._tabela_umow.rowCount() == 1
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dialog_umowy_niesie_liczbe_platnikow_pit2_i_wniosek_31c(qtbot):
    """Okno przekazuje liczbę płatników z PIT-2 (art. 31b ust. 3) i wniosek z art. 31c do tej samej usługi co CLI."""
    dialog = modul_ekranu._DodajUmoweDialog()
    qtbot.addWidget(dialog)
    dialog._pit2_platnikow.setCurrentIndex(dialog._pit2_platnikow.findData("3"))
    dialog._wniosek_31c.setCurrentIndex(dialog._wniosek_31c.findData("tak"))

    dane = dialog.dane()

    assert dane["pit2_platnikow"] == 3
    assert dane["wniosek_31c"] is True


def test_okno_stopy_bez_braku_przy_do_dziewieciu_ubezpieczonych(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Przy do dziewięciu ubezpieczonych (z właścicielem JDG) okno nie pisze „Brak wpisanej stopy”:
    stopa jest z rozporządzenia, a komunikat przychodzi z tej samej usługi co w CLI i na stronie."""
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(
        place_kartoteka,
        "liczba_ubezpieczonych_do_stopy",
        lambda conn, dzien, *, dolicz_wlasciciela: Fraction(8 + dolicz_wlasciciela),
    )
    cfg = _cfg(tmp_path, "jdg")
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranKartotekaPlacowa(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        assert "Brak wpisanej stopy" not in ekran._werdykt_stop.text()
        assert "1,67 %" in ekran._werdykt_stop.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dialog_statusu_osoby_niesie_wybory_do_uslugi(qtbot):
    """Okno przekazuje do usługi PESEL, prawo do emerytury lub renty, stopień i datę od tak, jak wybrano."""
    dialog = _StatusOsobyDialog()
    qtbot.addWidget(dialog)
    dialog._pesel.setText("90010100009")
    dialog._prawo.setCurrentIndex(dialog._prawo.findData("renta"))
    dialog._stopien.setCurrentIndex(dialog._stopien.findData("2"))
    dialog._od.setText("2026-11-01")
    assert dialog.dane() == {
        "pesel_tekst": "90010100009",
        "prawo_emerytury_renty": "renta",
        "stopien_tekst": "2",
        "od_dnia_tekst": "2026-11-01",
    }


def test_okno_potwierdza_ciaglosc_iwa_przez_usluge(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Przycisk „Potwierdź ciągłość ZUS-IWA” pyta o rok i zapisuje go przez tę samą usługę co CLI."""
    import sqlite3

    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("2025", True))
    cfg = _cfg(tmp_path, "sp_zoo")
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranKartotekaPlacowa(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        ekran._potwierdz_iwa()

        def rok_zapisany() -> bool:
            with sqlite3.connect(sciezka_bazy) as polaczenie:
                return polaczenie.execute("SELECT rok FROM iwa_ciaglosc_zgloszenia").fetchall() == [(2025,)]

        qtbot.waitUntil(rok_zapisany, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zwolnienie_w_oknie(monkeypatch, *, rodzaj: str, data: str, rok_od: str = "", dzieci: str = "") -> None:
    """Okno zwolnienia z wypełnionymi polami i „Ok”: `exec` zastępuje klik, a `dane()` zostaje prawdziwe,
    więc test idzie przez to, co okno faktycznie zbiera."""

    def wypelnij_i_zatwierdz(self):
        self._rodzaj.setCurrentIndex(self._rodzaj.findData(rodzaj))
        self._data.setText(data)
        self._rok_od.setText(rok_od)
        self._dzieci.setText(dzieci)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZwolnienieArt21Dialog, "exec", wypelnij_i_zatwierdz)


def test_okno_zwolnienia_pokazuje_zapisany_stan_i_bez_wyboru_nie_kasuje(qtbot, monkeypatch):
    """Umowa ma zapisane zwolnienie pkt 154 z 1.12.2026. Okno pokazuje ten rodzaj i datę (wynik: "emeryt_154",
    "2026-12-01"). Bez wyboru pozycji „Ok” jest odmową, a kasowanie (rodzaj None) wymaga wyboru pozycji
    „brak (kasuje zwolnienie)”, czyli indeksu 1."""
    from datetime import date
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMessageBox

    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: ostrzezenia.append(args[2]))
    umowa = SimpleNamespace(
        imie="Anna",
        nazwisko="Testowa",
        zwolnienie_art21="emeryt_154",
        zwolnienie_data=date(2026, 12, 1),
        zwolnienie_rok_od=None,
        zwolnienie_dzieci=None,
    )
    dialog = modul_ekranu._ZwolnienieArt21Dialog(umowa)
    qtbot.addWidget(dialog)
    assert dialog.dane()["rodzaj"] == "emeryt_154"
    assert dialog.dane()["data_tekst"] == "2026-12-01"

    dialog._rodzaj.setCurrentIndex(0)
    dialog.accept()
    assert len(ostrzezenia) == 1
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog._rodzaj.setCurrentIndex(1)
    # Kasowanie wysyła same puste dane: zapisana data z okna nie może trafić do usługi, która odrzuca daty przy `--skasuj`.
    assert dialog.dane() == {"rodzaj": None, "data_tekst": "", "rok_od_tekst": "", "dzieci_tekst": ""}
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_znacznik_fep_z_okna_zapisuje_dzien_i_podstawe(qtbot, watek_z_umowa, monkeypatch):
    """Znacznik FEP z okna: dzień i podstawa idą do usługi (ta sama co CLI `place fep ustaw`) i zostają w kartotece osoby."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)

    def wypelnij_i_zatwierdz(self):
        self._od_dnia.setText("2026-11-15")
        self._podstawa.setText("praca pod ziemią, wpis kadrowy")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZnacznikFepDialog, "exec", wypelnij_i_zatwierdz)
    ekran._znacznik_fep()

    def zapisane() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute("SELECT od_dnia, podstawa FROM ubezpieczony_fep").fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(lambda: bool(zapisane()), timeout=5000)
    assert zapisane() == [("2026-11-15", "praca pod ziemią, wpis kadrowy")]


def test_zakonczenie_fep_z_okna_zapisuje_ostatni_dzien(qtbot, watek_z_umowa, monkeypatch):
    """Zakończenie FEP z okna: ostatni dzień obowiązku idzie do tej samej usługi co CLI `place fep zakoncz`."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)

    def wypelnij_znacznik(self):
        self._od_dnia.setText("2026-10-01")
        self._podstawa.setText("praca pod ziemią, wpis kadrowy")
        return QDialog.DialogCode.Accepted

    def wypelnij_koniec(self):
        self._do_dnia.setText("2026-11-30")
        return QDialog.DialogCode.Accepted

    def zapisane_do() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute("SELECT do_dnia FROM ubezpieczony_fep").fetchall()
        finally:
            baza.close()

    monkeypatch.setattr(modul_ekranu._ZnacznikFepDialog, "exec", wypelnij_znacznik)
    ekran._znacznik_fep()
    qtbot.waitUntil(lambda: zapisane_do() == [(None,)], timeout=5000)

    monkeypatch.setattr(modul_ekranu._ZakonczenieFepDialog, "exec", wypelnij_koniec)
    ekran._zakoncz_fep()
    qtbot.waitUntil(lambda: zapisane_do() == [("2026-11-30",)], timeout=5000)


def test_zwolnienie_pkt_154_z_okna_zapisuje_oswiadczenie(qtbot, watek_z_umowa, monkeypatch):
    """Pkt 154 z okna: rodzaj i data oświadczenia idą do usługi i zostają w tabeli zwolnień."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    _zwolnienie_w_oknie(monkeypatch, rodzaj="emeryt_154", data="2026-12-01")

    ekran._zwolnienie()

    def zapisane() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute(
                "SELECT rodzaj, data_oswiadczenia, rok_od, dzieci FROM umowa_zwolnienie_art21"
            ).fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(lambda: bool(zapisane()), timeout=5000)
    assert zapisane() == [("emeryt_154", "2026-12-01", None, None)]


def test_zwolnienie_pkt_153_bez_dzieci_z_okna_to_odmowa_bez_wiersza(qtbot, watek_z_umowa, monkeypatch):
    """Pkt 153 bez liczby dzieci: usługa odmawia, okno pokazuje jej komunikat i wiersz nie powstaje."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    odmowy: list[BaseException] = []
    monkeypatch.setattr(
        modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
    )
    _zwolnienie_w_oknie(monkeypatch, rodzaj="rodzina_153", data="2026-12-01")

    ekran._zwolnienie()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "co najmniej 4 dzieci" in str(odmowy[0])
    baza = db.polacz(sciezka_bazy)
    try:
        assert baza.execute("SELECT count(*) FROM umowa_zwolnienie_art21").fetchone()[0] == 0
    finally:
        baza.close()


def _status_w_oknie(monkeypatch, *, pesel: str, prawo: str, stopien: str, od: str = "2026-11-01") -> None:
    """Okno „Status osoby” z wybranymi polami i „Ok”: `exec` zastępuje klik, `dane()` zostaje prawdziwe."""

    def wypelnij_i_zatwierdz(self):
        self._pesel.setText(pesel)
        self._prawo.setCurrentIndex(self._prawo.findData(prawo))
        self._stopien.setCurrentIndex(self._stopien.findData(stopien))
        self._od.setText(od)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._StatusOsobyDialog, "exec", wypelnij_i_zatwierdz)


def test_status_osoby_z_okna_zapisuje_karte(qtbot, watek_z_umowa, monkeypatch):
    """Prawo do renty i stopień z okna idą do usługi i zostają w karcie osoby. Te dwa pola dają piąty i szósty
    znak kodu tytułu w DRA i RCA, więc okno nie podstawia żadnej wartości za użytkownika."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _status_w_oknie(monkeypatch, pesel=PESEL_PRACOWNIKA, prawo="renta", stopien="3")

    ekran._status_osoby()

    def karta() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute(
                "SELECT prawo_emerytury_renty, stopien_niepelnosprawnosci FROM ubezpieczony"
            ).fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(lambda: karta() == [("2", "3")], timeout=5000)
    assert karta() == [("2", "3")]


def _dane_osoby_w_oknie(monkeypatch, *, pesel: str, nazwisko_rodowe: str, obywatelstwo: str) -> None:
    def wypelnij_i_zatwierdz(self):
        self._pesel.setText(pesel)
        self._nazwisko_rodowe.setText(nazwisko_rodowe)
        self._obywatelstwo.setText(obywatelstwo)
        self._kod_zawodu.setText(DANE_OSOBY["kod_zawodu"])
        self._kod_oddzialu_nfz.setText(DANE_OSOBY["kod_oddzialu_nfz"])
        for klucz, pole in self._pola_adresu.items():
            pole.setText(DANE_OSOBY[klucz])
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._DaneZgloszeniaOsobyDialog, "exec", wypelnij_i_zatwierdz)


def test_wczytany_pesel_w_oknie_danych_osoby_nie_do_zmiany(qtbot):
    """Okno „Dane osoby do zgłoszenia” otwiera się z PESEL, który już wczytano z kartoteki. Pole PESEL jest tylko do
    odczytu, więc nie da się wpisać go pod inną osobę. Przed poprawką pole było edytowalne i zapis brał bieżący tekst."""
    dialog = modul_ekranu._DaneZgloszeniaOsobyDialog(PESEL_PRACOWNIKA, {"nazwisko_rodowe": "Testowa"})
    qtbot.addWidget(dialog)

    assert dialog._pesel.text() == PESEL_PRACOWNIKA
    assert dialog._pesel.isReadOnly() is True


def test_dane_osoby_z_okna_zapisuja_karte(qtbot, watek_z_umowa, monkeypatch):
    """Nazwisko rodowe i obywatelstwo z okna idą do usługi i zostają w karcie osoby, z której bierze je blok IV ZUA."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    from PySide6.QtWidgets import QInputDialog

    # `_dane_osoby` najpierw pyta o PESEL osoby. Globalna zapadka odmawia `("", False)`, więc bez tej odpowiedzi
    # przycisk nie rusza odczytu i zapis nigdy nie przychodzi.
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (PESEL_PRACOWNIKA, True))
    _dane_osoby_w_oknie(monkeypatch, pesel=PESEL_PRACOWNIKA, nazwisko_rodowe="Nowak", obywatelstwo="polskie")

    ekran._dane_osoby()

    from eliczydlo.place import kartoteka as place_kartoteka

    kolumny = place_kartoteka.KOLUMNY_DANYCH_ZGLOSZENIA
    # Usługa zapisuje puste pola jako NULL i kod pocztowy bez myślnika; reszta to wpisane wartości.
    oczekiwane = {k: (v or None) for k, v in DANE_OSOBY.items()}
    oczekiwane |= {"nazwisko_rodowe": "Nowak", "zameldowanie_kod": "00001"}

    def karta() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute(f"SELECT {', '.join(kolumny)} FROM ubezpieczony").fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(lambda: karta() == [tuple(oczekiwane[k] for k in kolumny)], timeout=5000)


def _znacznik_w_oknie(monkeypatch, *, pesel: str, stopien: str, od: str, do: str, podstawa: str) -> None:
    """Okno „Znacznik niepełnosprawności” z wpisanymi polami i „Ok”: `exec` zastępuje klik, `dane()` zostaje prawdziwe."""

    def wypelnij_i_zatwierdz(self):
        self._pesel.setText(pesel)
        self._stopien.setCurrentIndex(self._stopien.findData(stopien))
        self._od.setText(od)
        self._do.setText(do)
        self._podstawa.setText(podstawa)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZnacznikDialog, "exec", wypelnij_i_zatwierdz)


def test_znacznik_z_okna_zapisuje_wiersz(qtbot, watek_z_umowa, monkeypatch):
    """Znacznik z okna idzie przez `zapisz_znacznik_niepelnosprawnosci` i zostaje w tabeli z podstawą.
    Puste pole „Do” znaczy orzeczenie bez terminu (NULL)."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _znacznik_w_oknie(
        monkeypatch,
        pesel=PESEL_PRACOWNIKA,
        stopien="umiarkowany",
        od="2026-01-01",
        do="",
        podstawa="orzeczenie testowe",
    )

    # Potwierdzenie zapisu jest modalne, więc test je tłumi.
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    ekran._znacznik()

    def wiersze_znacznika() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute(
                "SELECT stopien, od, do, podstawa FROM znacznik_niepelnosprawnosci"
            ).fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(
        lambda: wiersze_znacznika() == [("umiarkowany", "2026-01-01", None, "orzeczenie testowe")],
        timeout=5000,
    )


def test_zfss_potwierdza_wybor(qtbot, watek_z_umowa, monkeypatch):
    """Po zapisie ZFŚS okno mówi, jaki wybór poszł do bazy: tu „tak”, więc fundusz włączony."""
    cfg, watek, _sciezka = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _okno, _tytul, tekst: komunikaty.append(tekst))

    def wypelnij_i_zatwierdz(self):
        self._wybor.setCurrentIndex(self._wybor.findData("tak"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZfssDialog, "exec", wypelnij_i_zatwierdz)
    ekran._zfss_dobrowolny()

    qtbot.waitUntil(lambda: komunikaty == ["Fundusz na wniosek pracodawcy: włączony."], timeout=5000)


def test_zapis_znacznika_pokazuje_numer(qtbot, watek_z_umowa, monkeypatch):
    """Po zapisie znacznika okno podaje jego numer i pokazuje wiersz z tym numerem w tabeli „Znaczniki
    niepełnosprawności”. Numer jest tym, którym zamyka się albo usuwa wpis, więc bez niego wpisu nie da się wskazać."""
    cfg, watek, _sciezka = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _okno, _tytul, tekst: komunikaty.append(tekst))
    _znacznik_w_oknie(
        monkeypatch,
        pesel=PESEL_PRACOWNIKA,
        stopien="umiarkowany",
        od="2026-01-01",
        do="",
        podstawa="orzeczenie testowe",
    )

    ekran._znacznik()

    qtbot.waitUntil(lambda: komunikaty == ["Zapisano znacznik niepełnosprawności, numer 1."], timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_znacznikow.rowCount() == 1, timeout=5000)
    wiersz = [ekran._tabela_znacznikow.item(0, k).text() for k in range(6)]
    # Osoba z umowy testowej (Anna Testowa), bez końca: „Do” puste w formularzu daje „bez końca” w tabeli.
    assert wiersz == ["1", "Anna Testowa", "umiarkowany", "2026-01-01", "bez końca", "orzeczenie testowe"]


def test_zamkniecie_i_usuniecie_podaja_numer(qtbot, watek_z_umowa, monkeypatch):
    """Zamknięcie znacznika z okna potwierdza jego numer i pokazuje nowy koniec w tabeli; usunięcie potwierdza
    numer i czyści tabelę. Oba przez te same usługi co CLI."""
    cfg, watek, _sciezka = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _okno, _tytul, tekst: komunikaty.append(tekst))
    _znacznik_w_oknie(
        monkeypatch,
        pesel=PESEL_PRACOWNIKA,
        stopien="umiarkowany",
        od="2026-01-01",
        do="",
        podstawa="orzeczenie testowe",
    )
    ekran._znacznik()
    qtbot.waitUntil(lambda: ekran._tabela_znacznikow.rowCount() == 1, timeout=5000)

    def zamknij_w_oknie(self):
        self._numer.setText("1")
        self._do.setText("2026-09-30")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZnacznikZmianaDialog, "exec", zamknij_w_oknie)
    ekran._zamknij_znacznik()
    qtbot.waitUntil(
        lambda: komunikaty[-1:] == ["Zamknięto znacznik nr 1. Nowy koniec jest w tabeli na ekranie."],
        timeout=5000,
    )
    qtbot.waitUntil(lambda: ekran._tabela_znacznikow.item(0, 4).text() == "2026-09-30", timeout=5000)

    def usun_w_oknie(self):
        self._numer.setText("1")
        self._powod.setText("orzeczenie wpisane dwa razy")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZnacznikZmianaDialog, "exec", usun_w_oknie)
    ekran._usun_znacznik()
    qtbot.waitUntil(
        lambda: komunikaty[-1:] == ["Usunięto znacznik nr 1. Ślad z powodem jest w dzienniku."],
        timeout=5000,
    )
    qtbot.waitUntil(lambda: ekran._tabela_znacznikow.rowCount() == 0, timeout=5000)


def test_zestawienie_zfss_z_okna_pokazuje_odpis(qtbot, watek_z_umowa, monkeypatch):
    """Odpis na ZFŚS z okna: ta sama usługa co w CLI; po wyborze funduszu na wniosek jeden etat daje 2943,23 zł."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    baza = db.polacz(sciezka_bazy)
    try:
        baza.execute("INSERT INTO zfss_fundusz (id, dobrowolny) VALUES (1, 1)")
        baza.commit()
    finally:
        baza.close()

    def wpisz_rok(self):
        self._pole.setText("2026")
        return QDialog.DialogCode.Accepted

    komunikaty: list[str] = []
    monkeypatch.setattr(modul_ekranu._OkresDialog, "exec", wpisz_rok)
    monkeypatch.setattr(
        modul_ekranu.QMessageBox,
        "information",
        lambda _rodzic, _tytul, tekst: komunikaty.append(tekst),
    )

    ekran._zestawienie_zfss()

    qtbot.waitUntil(lambda: any("2943.23 zł" in k for k in komunikaty), timeout=5000)


def _zestawienie_pfron_w_oknie(monkeypatch, *, wylaczone: str, z_orzeczeniem: str) -> None:
    """Okno PFRON z wpisanymi polami i „Ok”: `exec` zastępuje klik, a `wylaczone()` i `z_orzeczeniem()`
    zostają prawdziwe, więc usługa dostaje dokładnie to, co wpisano."""

    def wypelnij_i_zatwierdz(self):
        self._okres.setText("2026-12")
        self._wylaczone.setText(wylaczone)
        self._z_orzeczeniem.setText(z_orzeczeniem)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._PfronZestawienieDialog, "exec", wypelnij_i_zatwierdz)


def test_zestawienie_pfron_z_okna_przekazuje_wylaczone_etaty(qtbot, watek_z_umowa, monkeypatch):
    """Kartoteka ma jeden etat (umowa 1/1), a okno podaje 2 etaty wyłączonych. Usługa odmawia, bo wyłączonych
    nie może być więcej niż stan 1. Gdyby okno zgubiło pole albo podało 0, odmowy by nie było."""
    cfg, watek, _sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _zestawienie_pfron_w_oknie(monkeypatch, wylaczone="2", z_orzeczeniem="")
    odmowy: list[BaseException] = []
    monkeypatch.setattr(
        modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
    )

    ekran._zestawienie_pfron()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "więcej niż stan" in str(odmowy[0]) and "(podano 2)" in str(odmowy[0])


def test_zestawienie_pfron_z_orzeczeniem_wieksze_od_wylaczonych_to_odmowa(qtbot, watek_z_umowa, monkeypatch):
    """Pole „z orzeczeniem” idzie do usługi osobno: przy zero wyłączonych wpisane 1 to odmowa z liczbą 0."""
    cfg, watek, _sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _zestawienie_pfron_w_oknie(monkeypatch, wylaczone="0", z_orzeczeniem="1")
    odmowy: list[BaseException] = []
    monkeypatch.setattr(
        modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
    )

    ekran._zestawienie_pfron()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "więcej niż wyłączonych 0" in str(odmowy[0]) and "(podano 1)" in str(odmowy[0])


def test_zestawienie_pfron_bez_wylaczen_z_okna_pokazuje_brak_obowiazku(qtbot, watek_z_umowa, monkeypatch):
    """Przy jednym etacie i zerach w obu polach wpłaty nie ma: zestawienie mówi „Brak obowiązku wpłaty”."""
    cfg, watek, _sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _zestawienie_pfron_w_oknie(monkeypatch, wylaczone="0", z_orzeczeniem="0")
    komunikaty: list[str] = []
    monkeypatch.setattr(
        modul_ekranu.QMessageBox,
        "information",
        lambda _rodzic, _tytul, tekst: komunikaty.append(tekst),
    )

    ekran._zestawienie_pfron()

    qtbot.waitUntil(lambda: any("Brak obowiązku wpłaty" in k for k in komunikaty), timeout=5000)


def test_opis_pfron_z_obowiazkiem_pokazuje_kwote_i_zastrzezenie():
    """30 etatów, jedna osoba w stopniu znacznym: brakuje 0,8 etatu, 9317,01 x 40,65 % x 0,8 = 3029,89 zł, czyli 3030 zł.
    Zestawienie w oknie pokazuje kwotę i zastrzeżenie o obniżeniach. Gałąź z obowiązkiem czyta pole `zastrzezenie`."""
    wplata = place_pfron.oblicz(
        okres="2026-12",
        etaty_zatrudnienia=Decimal("30"),
        etaty_niepelnosprawnych=Decimal("1"),
        dzien=date(2026, 12, 1),
        niepelnosprawni_ze_stopniem=1,
    )

    opis = modul_ekranu._opis_pfron(wplata)

    assert opis.startswith("Wpłata za 2026-12: 3030 zł\n")
    assert "\nZastrzeżenie: program liczy wskaźnik 6 %" in opis


def _podstawa_w_oknie(monkeypatch, *, miesiac_od: str, kwota: str, miesiac_do: str = "") -> None:
    """Dialog „Podstawa z etatu” z wpisanymi polami i „Ok”: `exec` zastępuje klik, a `miesiac_od()`,
    `miesiac_do()` i `kwota()` zostają prawdziwe, więc test idzie przez to, co dialog faktycznie zbiera."""

    def wypelnij_i_zatwierdz(self):
        self._miesiac_od.setText(miesiac_od)
        self._kwota.setText(kwota)
        if miesiac_do:
            self._trwa.setChecked(False)
            self._miesiac_do.setText(miesiac_do)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(PodstawaEtatuDialog, "exec", wypelnij_i_zatwierdz)


def _podstawy_i_dziennik(sciezka_bazy) -> tuple[list[tuple[object, ...]], int]:
    baza = db.polacz(sciezka_bazy)
    try:
        okna = baza.execute(
            "SELECT ubezpieczony_id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu"
        ).fetchall()
        zdarzenia = baza.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'podstawa_etatu_zapisana'"
        ).fetchone()[0]
        return okna, zdarzenia
    finally:
        baza.close()


def test_podstawa_z_etatu_z_okna_zapisuje_okno_i_dziennik_w_spolce(
    qtbot, watek_z_umowa, pomost_zadan, monkeypatch
):
    """Zleceniobiorca spółki w zbiegu z etatem: podstawa z okna „Osoby i umowy” idzie przez tę samą
    usługę co `podatki podstawa-etatu`, zapisuje okno osoby z jej kartoteki i wpis w dzienniku."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    assert not ekran._przycisk_podstawa_etatu.isEnabled()
    ekran._tabela_umow.selectRow(0)
    assert ekran._przycisk_podstawa_etatu.isEnabled()
    _podstawa_w_oknie(monkeypatch, miesiac_od="2027-01", kwota="4950,00")

    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_PODSTAWA_ETATU, timeout=5000):
        ekran._przycisk_podstawa_etatu.click()

    baza = db.polacz(sciezka_bazy)
    try:
        osoba = baza.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    finally:
        baza.close()
    assert _podstawy_i_dziennik(sciezka_bazy) == ([(osoba, "2027-01", None, "4950.00")], 1)


def test_podstawa_z_etatu_nakladajaca_sie_z_okna_to_odmowa_bez_zapisu(
    qtbot, watek_z_umowa, monkeypatch
):
    """Okno 10.2026 obok zamkniętego okna 07.2026–12.2026 to odmowa usługi: jeden miesiąc ma jedną
    podstawę. Okno pokazuje komunikat, a kartoteka zostaje bez zmian."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    baza = db.polacz(sciezka_bazy)
    osoba = baza.execute("SELECT id FROM ubezpieczony").fetchone()[0]
    polecenia.zapisz_podstawe_etatu(
        cfg, baza, kontekst=kontekst_testowy(), ubezpieczony_id=osoba,
        miesiac_od="2026-07", miesiac_do="2026-12", kwota_tekst="4806,00",
    )
    baza.close()
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    odmowy: list[BaseException] = []
    monkeypatch.setattr(
        modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
    )
    _podstawa_w_oknie(monkeypatch, miesiac_od="2026-10", kwota="5000,00")

    ekran._przycisk_podstawa_etatu.click()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "nachodzi" in str(odmowy[0])
    assert _podstawy_i_dziennik(sciezka_bazy) == ([(osoba, "2026-07", "2026-12", "4806.00")], 1)


def _zamknij_podstawe_w_oknie(monkeypatch, *, miesiac_do: str, potwierdzam: bool) -> None:
    """Dialog „Zamknij podstawę z etatu” z wpisanym miesiącem i zaznaczeniem potwierdzenia: `exec` zastępuje klik,
    a `miesiac_tekst()` i `potwierdzam_korekte_dra()` zostają prawdziwe."""

    def wypelnij_i_zatwierdz(self):
        self._miesiac.setText(miesiac_do)
        self._potwierdzenie_korekty.setChecked(potwierdzam)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ZamknijPodstaweEtatuDialog, "exec", wypelnij_i_zatwierdz)


def _zrob_wlascicielem(sciezka_bazy, osoba: int) -> None:
    """Rozliczone miesiące liczą się tylko przy roli właściciela (`podatki.ubezpieczenie._rozliczone_osoby`),
    a kartoteka zakłada osobę jako pracownika. Zamknięcie z korektą DRA testuje się więc na właścicielu."""
    baza = db.polacz(sciezka_bazy)
    try:
        baza.execute("UPDATE ubezpieczony SET rola = 'wlasciciel' WHERE id = ?", (osoba,))
        baza.commit()
    finally:
        baza.close()


def _zdarzenia_dziennika(sciezka_bazy, operacja: str) -> int:
    baza = db.polacz(sciezka_bazy)
    try:
        return baza.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]
    finally:
        baza.close()


def test_zamknij_podstawe_etatu_z_okna_bez_potwierdzenia_odmawia_a_z_potwierdzeniem_zapisuje(
    qtbot, watek_z_umowa, pomost_zadan, monkeypatch
):
    """Osoba z kartoteki z oknem od 2026-01 i wpłaconym składką za 2026-06, czyli miesiącem po zamykanym 2026-05.
    Bez zaznaczonego potwierdzenia korekty DRA okno odmawia z treścią usługi i zostaje otwarte. Z zaznaczeniem
    zamknięcie przechodzi, a komunikat wymienia 2026-06 do korekty DRA. Ta sama usługa co strona i CLI."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    baza = db.polacz(sciezka_bazy)
    try:
        osoba = baza.execute("SELECT id FROM ubezpieczony").fetchone()[0]
        polecenia.zapisz_podstawe_etatu(
            cfg, baza, kontekst=kontekst_testowy(), ubezpieczony_id=osoba,
            miesiac_od="2026-01", miesiac_do=None, kwota_tekst="4806,00",
        )
        wplaty.zapisz(
            baza,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(2026, 7, 10),
            okres="2026-06",
            kwota=Decimal("432.54"),
        )
        baza.commit()
    finally:
        baza.close()
    _zrob_wlascicielem(sciezka_bazy, osoba)

    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    odmowy: list[BaseException] = []
    monkeypatch.setattr(
        modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
    )
    _zamknij_podstawe_w_oknie(monkeypatch, miesiac_do="2026-05", potwierdzam=False)

    ekran._przycisk_zamknij_podstawe.click()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "potwierdzenia korekty DRA" in str(odmowy[0])
    assert _podstawy_i_dziennik(sciezka_bazy)[0] == [(osoba, "2026-01", None, "4806.00")]
    assert _zdarzenia_dziennika(sciezka_bazy, "podstawa_etatu_zamknieta") == 0

    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: komunikaty.append(a[2])))
    _zamknij_podstawe_w_oknie(monkeypatch, miesiac_do="2026-05", potwierdzam=True)

    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_ZAMKNIJ_PODSTAWE_ETATU, timeout=5000):
        ekran._przycisk_zamknij_podstawe.click()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)

    assert "Za miesiące 2026-06 trzeba złożyć korektę DRA" in komunikaty[0], komunikaty[0]
    assert _podstawy_i_dziennik(sciezka_bazy)[0] == [(osoba, "2026-01", "2026-05", "4806.00")]
    assert _zdarzenia_dziennika(sciezka_bazy, "podstawa_etatu_zamknieta") == 1


def _watek_z_umowa_w_formie(qtbot, tmp_path, pomost_zadan, zamknij_watek, forma: str):
    """Kartoteka z jedną umową pracownika na podanej formie prawnej; zwraca konfigurację, wątek i ścieżkę bazy."""
    cfg = _cfg(tmp_path, forma)
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_tabela_podstaw_pokazuje_okno_zapisane_z_ekranu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch, forma
):
    """Podstawa z etatu idzie z okna do usługi, a tabela „Podstawa z etatu wybranej osoby” pokazuje zapisane okno.
    Przed zapisem osoba bez okien dostaje werdykt, nie stare dane. Obie formy: spółka zapisuje bez odczytu."""
    cfg, watek, _sciezka_bazy = _watek_z_umowa_w_formie(qtbot, tmp_path, pomost_zadan, zamknij_watek, forma)
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    qtbot.waitUntil(lambda: "Ta osoba nie ma jeszcze podstawy" in ekran._werdykt_podstaw.text(), timeout=5000)
    assert ekran._tabela_podstaw.rowCount() == 0
    _podstawa_w_oknie(monkeypatch, miesiac_od="2027-01", kwota="4950,00")

    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_PODSTAWA_ETATU, timeout=5000):
        ekran._przycisk_podstawa_etatu.click()

    qtbot.waitUntil(lambda: ekran._tabela_podstaw.rowCount() == 1, timeout=5000)
    assert _teksty_tabeli(ekran._tabela_podstaw) == ["2027-01", "nadal", formatuj_kwote(Decimal("4950.00"))]
    assert ekran._werdykt_podstaw.text() == ""


def test_tabela_podstaw_wraca_do_osoby_po_zapisie_i_znika_po_zmianie_podmiotu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Zapis przeładowuje umowy, a tabela czyta okna tej samej osoby; po zmianie podmiotu tabela znika."""
    cfg, watek, _sciezka_bazy = _watek_z_umowa_w_formie(qtbot, tmp_path, pomost_zadan, zamknij_watek, "sp_zoo")
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    _podstawa_w_oknie(monkeypatch, miesiac_od="2027-01", kwota="4950,00")
    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_PODSTAWA_ETATU, timeout=5000):
        ekran._przycisk_podstawa_etatu.click()
    qtbot.waitUntil(lambda: ekran._tabela_podstaw.rowCount() == 1, timeout=5000)

    assert ekran._osoba_podstaw is not None
    assert _teksty_tabeli(ekran._tabela_podstaw)[0] == "2027-01"

    ekran._podmiot_zmieniony("0000000000")
    assert ekran._tabela_podstaw.rowCount() == 0
    assert ekran._osoba_podstaw is None
    assert ekran._werdykt_podstaw.text() == modul_ekranu._ZDANIE_PODSTAWY_BEZ_OSOBY


_PESEL_ADAMA = "44051401458"


def _dodaj_umowe_osoby(cfg: Konfiguracja, sciezka_bazy, *, imie: str, nazwisko: str, pesel: str) -> None:
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            imie=imie,
            nazwisko=nazwisko,
            pesel=pesel,
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=True,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/1",
        )
    finally:
        conn.close()


def test_zaznaczenie_umowy_zostaje_przy_tej_osobie_po_dodaniu_wczesniejszej(qtbot, watek_z_umowa, pomost_zadan):
    """N6: po dodaniu osoby, która w kartotece stoi przed zaznaczoną, zaznaczenie zostaje przy tej samej umowie.
    Lista idzie po nazwisku, więc „Abacki” trafia przed „Testowa”: Adam Abacki zajmuje wiersz 0, a Anna Testowa
    przechodzi na wiersz 1. Zaznaczenie trzymane po numerze wiersza wskazałoby po odświeżeniu Adama, a zakończenie
    umowy poszłoby na jego umowę."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    anna = ekran._zaznaczona_umowa()
    assert anna is not None and anna.imie == "Anna"

    _dodaj_umowe_osoby(cfg, sciezka_bazy, imie="Adam", nazwisko="Abacki", pesel=_PESEL_ADAMA)
    with pomost_zadan.czekaj_na(qtbot, modul_ekranu._POL_UMOWY, timeout=5000):
        ekran.odswiez()
    _czekaj_na_odczyt(qtbot, ekran)

    assert ekran._tabela_umow.rowCount() == 2
    assert ekran._tabela_umow.item(0, 0).text() == "Adam Abacki"
    zaznaczona = ekran._zaznaczona_umowa()
    assert zaznaczona is not None
    assert zaznaczona.id == anna.id
    assert zaznaczona.imie == "Anna"


def _umowa_w_bazie(sciezka_bazy) -> list[tuple[object, ...]]:
    baza = db.polacz(sciezka_bazy)
    try:
        return baza.execute(
            "SELECT rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu, kup, pit2, ppk FROM umowa_placowa"
        ).fetchall()
    finally:
        baza.close()


def _zakres_umowy(sciezka_bazy) -> list[str]:
    baza = db.polacz(sciezka_bazy)
    try:
        return sorted(w[0] for w in baza.execute("SELECT skladka FROM zakres_skladek_umowy").fetchall())
    finally:
        baza.close()


def _wpisy_dziennika(sciezka_bazy, operacja: str) -> int:
    baza = db.polacz(sciezka_bazy)
    try:
        return baza.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]
    finally:
        baza.close()


def test_korekta_umowy_bez_zmian_zostawia_wiersz_i_zakres(qtbot, watek_z_umowa, monkeypatch):
    """Korekta z okna bez zmiany pól: dialog wypełniony stanem umowy wysyła te same wartości. Wiersz umowy
    i zakres składek zostają identyczne, a usługa zapisuje jeden wpis korekty (nie odmawia po cichu)."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    wiersz_przed = _umowa_w_bazie(sciezka_bazy)
    zakres_przed = _zakres_umowy(sciezka_bazy)
    assert len(wiersz_przed) == 1 and zakres_przed

    monkeypatch.setattr(modul_ekranu._SkorygujUmoweDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    ekran._skoryguj_umowe()

    qtbot.waitUntil(lambda: _wpisy_dziennika(sciezka_bazy, "umowa_placowa_skorygowana") == 1, timeout=5000)
    assert _umowa_w_bazie(sciezka_bazy) == wiersz_przed
    assert _zakres_umowy(sciezka_bazy) == zakres_przed


def test_zakonczenie_umowy_z_okna_ustawia_ostatni_dzien(qtbot, watek_z_umowa, monkeypatch):
    """Zakończenie z okna: ostatni dzień 2026-12-31 wpisany w wierszu umowy od 2026-01-01 i jeden wpis dziennika."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)

    def wypelnij_i_zatwierdz(self):
        self._do.setText("2026-12-31")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZakonczUmoweDialog, "exec", wypelnij_i_zatwierdz)
    ekran._zakoncz_umowe()

    qtbot.waitUntil(lambda: _wpisy_dziennika(sciezka_bazy, "umowa_placowa_zakonczona") == 1, timeout=5000)
    assert [w[1:3] for w in _umowa_w_bazie(sciezka_bazy)] == [("2026-01-01", "2026-12-31")]


def test_dodanie_stopy_z_okna_zapisuje_okres_bez_konca(qtbot, watek_z_umowa, monkeypatch):
    """Stopa wypadkowa z okna od 2026-01-01 bez końca: jeden wiersz `stopa_wypadkowa_platnika` z tym
    początkiem i końcem NULL oraz jeden wpis dziennika zapisu stopy."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    def wypelnij_i_zatwierdz(self):
        self._od.setText("2026-01-01")
        self._do.setText("")
        self._stopa.setText("1,67")
        self._podstawa.setText("informacja ZUS, wpis testowy")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._DodajStopeDialog, "exec", wypelnij_i_zatwierdz)
    ekran._dodaj_stope()

    qtbot.waitUntil(lambda: _wpisy_dziennika(sciezka_bazy, "stopa_wypadkowa_zapisana") == 1, timeout=5000)
    baza = db.polacz(sciezka_bazy)
    try:
        okresy = baza.execute("SELECT obowiazuje_od, obowiazuje_do FROM stopa_wypadkowa_platnika").fetchall()
    finally:
        baza.close()
    assert okresy == [("2026-01-01", None)]


def _stopy_w_bazie(sciezka_bazy) -> list[tuple[object, ...]]:
    """Stopy jako (stopa liczbowo, początek, koniec). Stopa wraca jako liczba, bo zapis może dać `1.9` albo `1.90`."""
    from decimal import Decimal

    baza = db.polacz(sciezka_bazy)
    try:
        return [
            (Decimal(s.replace(",", ".")), od, do)
            for s, od, do in baza.execute(
                "SELECT stopa, obowiazuje_od, obowiazuje_do FROM stopa_wypadkowa_platnika ORDER BY id"
            ).fetchall()
        ]
    finally:
        baza.close()


def _dodaj_stope_w_oknie(qtbot, ekran, monkeypatch, sciezka_bazy) -> None:
    """Stopa 1,67 % od 2026-01-01 bez końca dodana z okna; czeka na zapis i na tabelę stóp, potem ją zaznacza."""

    def wypelnij_i_zatwierdz(self):
        self._od.setText("2026-01-01")
        self._do.setText("")
        self._stopa.setText("1,67")
        self._podstawa.setText("informacja ZUS, wpis testowy")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._DodajStopeDialog, "exec", wypelnij_i_zatwierdz)
    ekran._dodaj_stope()
    qtbot.waitUntil(lambda: _wpisy_dziennika(sciezka_bazy, "stopa_wypadkowa_zapisana") == 1, timeout=5000)
    qtbot.waitUntil(lambda: ekran._tabela_stop.rowCount() == 1, timeout=5000)
    ekran._tabela_stop.selectRow(0)


def test_korekta_stopy_z_okna_zmienia_te_sama_stope(qtbot, watek_z_umowa, monkeypatch):
    """Korekta stopy z okna: 1,67 % zmienia się na 1,90 % w tym samym wierszu, okres zostaje bez zmian."""
    from decimal import Decimal

    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _dodaj_stope_w_oknie(qtbot, ekran, monkeypatch, sciezka_bazy)
    assert _stopy_w_bazie(sciezka_bazy) == [(Decimal("1.67"), "2026-01-01", None)]

    def wypelnij_i_zatwierdz(self):
        self._stopa.setText("1,90")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._DodajStopeDialog, "exec", wypelnij_i_zatwierdz)
    ekran._skoryguj_stope()

    qtbot.waitUntil(
        lambda: _stopy_w_bazie(sciezka_bazy) == [(Decimal("1.90"), "2026-01-01", None)], timeout=5000
    )


def test_zakonczenie_stopy_z_okna_ustawia_ostatni_dzien(qtbot, watek_z_umowa, monkeypatch):
    """Zakończenie stopy z okna: ostatni dzień 2026-12-31 w wierszu stopy od 2026-01-01, bez drugiego wiersza."""
    from decimal import Decimal

    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _dodaj_stope_w_oknie(qtbot, ekran, monkeypatch, sciezka_bazy)

    def wypelnij_i_zatwierdz(self):
        self._do.setText("2026-12-31")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZakonczStopeDialog, "exec", wypelnij_i_zatwierdz)
    ekran._zakoncz_stope()

    qtbot.waitUntil(
        lambda: _stopy_w_bazie(sciezka_bazy) == [(Decimal("1.67"), "2026-01-01", "2026-12-31")], timeout=5000
    )


def test_zfss_na_wniosek_z_okna_zapisuje_fundusz(qtbot, watek_z_umowa, monkeypatch):
    """Wybór ZFŚS na wniosek z okna: fundusz dostaje dobrowolny = 1 i jeden wpis dziennika, tak jak w CLI."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    def wypelnij_i_zatwierdz(self):
        self._wybor.setCurrentIndex(self._wybor.findData("tak"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZfssDialog, "exec", wypelnij_i_zatwierdz)
    # Potwierdzenie zapisu jest modalne, więc test je tłumi.
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    ekran._zfss_dobrowolny()

    def fundusz() -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute("SELECT dobrowolny FROM zfss_fundusz").fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(lambda: fundusz() == [(1,)], timeout=5000)
    assert _wpisy_dziennika(sciezka_bazy, "zfss_dobrowolny_ustawiony") == 1


def test_zfss_bez_wyboru_nie_zamyka_okna(qtbot, monkeypatch):
    """OK bez wyboru „tak” albo „nie” nie przechodzi dalej: okno ostrzega, a dialog zostaje otwarty. Program nie
    zgaduje stanu funduszu z pustego pola."""
    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))
    zaakceptowano: list[bool] = []
    dialog = modul_ekranu._ZfssDialog()
    qtbot.addWidget(dialog)
    monkeypatch.setattr(dialog, "accept", lambda: zaakceptowano.append(True))

    dialog._sprobuj_zaakceptowac()

    assert len(ostrzezenia) == 1
    assert zaakceptowano == []


def test_zfss_wybor_nie_daje_wylaczenie_jawnie(qtbot):
    """Wybór „nie” idzie do usługi jako `wlaczony=False`, a „tak” jako True: dane dialogu zgadzają się z wyborem."""
    dialog = modul_ekranu._ZfssDialog()
    qtbot.addWidget(dialog)
    dialog._wybor.setCurrentIndex(dialog._wybor.findData("nie"))
    assert dialog.dane() == {"wlaczony": False}
    dialog._wybor.setCurrentIndex(dialog._wybor.findData("tak"))
    assert dialog.dane() == {"wlaczony": True}


def test_zamknij_i_usun_znacznik_z_okna(qtbot, watek_z_umowa, monkeypatch):
    """Zamknięcie i usunięcie znacznika z okna idą przez te same usługi co CLI: wiersz dostaje datę końca,
    a po usunięciu znika i dziennik niesie powód. Okna zastępują klik, `dane()` zostaje prawdziwe."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    _znacznik_w_oknie(
        monkeypatch,
        pesel=PESEL_PRACOWNIKA,
        stopien="umiarkowany",
        od="2026-01-01",
        do="",
        podstawa="orzeczenie testowe",
    )
    # Potwierdzenia zapisu są modalne, więc test je tłumi.
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    ekran._znacznik()

    def zapytaj(zapytanie: str) -> list[tuple[object, ...]]:
        baza = db.polacz(sciezka_bazy)
        try:
            return baza.execute(zapytanie).fetchall()
        finally:
            baza.close()

    qtbot.waitUntil(
        lambda: zapytaj("SELECT COUNT(*) FROM znacznik_niepelnosprawnosci") == [(1,)],
        timeout=5000,
    )

    def zamknij_w_oknie(self):
        self._numer.setText("1")
        self._do.setText("2026-09-30")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZnacznikZmianaDialog, "exec", zamknij_w_oknie)
    ekran._zamknij_znacznik()
    qtbot.waitUntil(
        lambda: zapytaj("SELECT do FROM znacznik_niepelnosprawnosci") == [("2026-09-30",)],
        timeout=5000,
    )

    def usun_w_oknie(self):
        self._numer.setText("1")
        self._powod.setText("wpisano z pomyłki")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(modul_ekranu._ZnacznikZmianaDialog, "exec", usun_w_oknie)
    ekran._usun_znacznik()
    qtbot.waitUntil(
        lambda: zapytaj("SELECT COUNT(*) FROM znacznik_niepelnosprawnosci") == [(0,)],
        timeout=5000,
    )
    [(powod,)] = zapytaj(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'znacznik_niepelnosprawnosci_usuniety'"
    )
    assert "wpisano z pomyłki" in str(powod)


def _zasiej_zlecenie_600(cfg: Konfiguracja, sciezka_bazy) -> None:
    """Zlecenie z kwotą należności 600,00 w umowie. Bez umowy o pracę osoby, więc korekta nie dotyka etatu."""
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_ZLECENIOBIORCY,
        rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="041100",
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu=None,
        naleznosc_umowy_tekst="600,00",
    )
    conn.close()


@pytest.fixture
def watek_z_zleceniem(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path, "sp_zoo")
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_zlecenie_600(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _naleznosc_w_bazie(sciezka_bazy) -> list[tuple[object, ...]]:
    """Należność i odpowiedź „nieokreślona” każdej umowy; kwota wraca jako liczba, bo zapis może dać `600.00`."""
    baza = db.polacz(sciezka_bazy)
    try:
        return [
            (None if kwota is None else Decimal(str(kwota)), nieokreslona)
            for kwota, nieokreslona in baza.execute(
                "SELECT naleznosc_umowy, naleznosc_nieokreslona FROM umowa_placowa ORDER BY id"
            ).fetchall()
        ]
    finally:
        baza.close()


def _formularz_korekty_z_naleznoscia(naleznosc: str, nieokreslona: bool):
    """`exec` formularza korekty: wpisuje kwotę i zaznaczenie tak, jak użytkownik, a `dane()` zostaje prawdziwe."""

    def wypelnij(self):
        self._naleznosc.setText(naleznosc)
        self._naleznosc_nieokreslona.setChecked(nieokreslona)
        return QDialog.DialogCode.Accepted

    return wypelnij


def test_korekta_zlecenia_z_okna_pusta_kwota_i_nieokreslona_zapisuje_odpowiedz(qtbot, watek_z_zleceniem, monkeypatch):
    """Pole kwoty puste i zaznaczone „nieokreślona” w korekcie zlecenia: wiersz dostaje brak kwoty i odpowiedź
    (None, 1), jak w CLI. Przed korektą wiersz ma kwotę 600,00."""
    cfg, watek, sciezka_bazy = watek_z_zleceniem
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    assert _naleznosc_w_bazie(sciezka_bazy) == [(Decimal("600"), 0)]

    monkeypatch.setattr(
        modul_ekranu._SkorygujUmoweDialog, "exec", _formularz_korekty_z_naleznoscia("", True)
    )
    ekran._skoryguj_umowe()

    qtbot.waitUntil(lambda: _wpisy_dziennika(sciezka_bazy, "umowa_placowa_skorygowana") == 1, timeout=5000)
    assert _naleznosc_w_bazie(sciezka_bazy) == [(None, 1)]


def test_korekta_zlecenia_z_okna_kwota_i_nieokreslona_naraz_to_odmowa_bez_zmiany(
    qtbot, watek_z_zleceniem, monkeypatch
):
    """Kwota 600,00 i zaznaczenie „nieokreślona” naraz: usługa odmawia, okno pokazuje odmowę, wiersz zostaje."""
    cfg, watek, sciezka_bazy = watek_z_zleceniem
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)

    odmowy: list[BaseException] = []
    monkeypatch.setattr(
        modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek)
    )
    monkeypatch.setattr(
        modul_ekranu._SkorygujUmoweDialog, "exec", _formularz_korekty_z_naleznoscia("600,00", True)
    )
    ekran._skoryguj_umowe()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "Oba naraz się wykluczają" in str(odmowy[0])
    assert _naleznosc_w_bazie(sciezka_bazy) == [(Decimal("600"), 0)]
    assert _wpisy_dziennika(sciezka_bazy, "umowa_placowa_skorygowana") == 0


def test_korekta_zlecenia_z_okna_nowa_kwota_zapisuje_sie(qtbot, watek_z_zleceniem, monkeypatch):
    """Kwota 150,00 wpisana w korekcie zastępuje 600,00 w wierszu umowy i zostaje w bazie."""
    cfg, watek, sciezka_bazy = watek_z_zleceniem
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)

    monkeypatch.setattr(
        modul_ekranu._SkorygujUmoweDialog, "exec", _formularz_korekty_z_naleznoscia("150,00", False)
    )
    ekran._skoryguj_umowe()

    qtbot.waitUntil(lambda: _wpisy_dziennika(sciezka_bazy, "umowa_placowa_skorygowana") == 1, timeout=5000)
    assert _naleznosc_w_bazie(sciezka_bazy) == [(Decimal("150"), 0)]


class _WpisPeselu:
    """Zastępuje `QInputDialog` w `kartoteka_placowa`: użytkownik wpisał PESEL z błędną cyfrą kontrolną."""

    @staticmethod
    def getText(*_args, **_kwargs) -> tuple[str, bool]:
        return "12345678901", True


def test_blad_odczytu_danych_osoby_odblokowuje_okno(qtbot, watek_z_umowa, monkeypatch):
    """Odczyt „Dane do zgłoszenia ZUS” z PESEL-em o złej cyfrze kontrolnej: odmowa usługi trafia do okna
    (`pokaz_blad_domenowy`), a nie do odbiorcy domyślnego. Przycisk wraca do stanu aktywnego.
    Bez trasy błędu przycisk zostaje wyszarzony do ponownego wejścia na ekran."""
    cfg, watek, _sciezka = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    domyslne: list[object] = []
    watek.router_bledow.ustaw_domyslnego(lambda id_polecenia, _wyjatek: domyslne.append(id_polecenia))
    odmowy: list[BaseException] = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(wyjatek))
    monkeypatch.setattr(modul_ekranu, "QInputDialog", _WpisPeselu)

    ekran._dane_osoby()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "cyfrę kontrolną" in str(odmowy[0])
    assert domyslne == []
    assert ekran._przycisk_dane_osoby.isEnabled()


def _podstawa_pracownika(sciezka_bazy, *, od: str, do: str | None, kwota: str) -> None:
    """Okno podstawy z etatu pracownika spółki (PESEL_PRACOWNIKA) zapisane silnikiem, jak robi to kartoteka."""
    baza = db.polacz(sciezka_bazy)
    try:
        osoba = baza.execute("SELECT id FROM ubezpieczony WHERE pesel = ?", (PESEL_PRACOWNIKA,)).fetchone()[0]
        podatki_ubezpieczenie.zapisz_podstawe_etatu(
            baza, ubezpieczony_id=osoba, miesiac_od=od, miesiac_do=do, kwota=Decimal(kwota)
        )
    finally:
        baza.close()


def _podstawy_w_bazie(sciezka_bazy) -> list[tuple[object, ...]]:
    baza = db.polacz(sciezka_bazy)
    try:
        return [
            tuple(w)
            for w in baza.execute(
                "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu ORDER BY miesiac_od"
            ).fetchall()
        ]
    finally:
        baza.close()


def _osoba_w_bazie(sciezka_bazy) -> tuple[object, ...]:
    baza = db.polacz(sciezka_bazy)
    try:
        return tuple(
            baza.execute("SELECT nazwisko, pesel FROM ubezpieczony WHERE pesel = ?", (PESEL_PRACOWNIKA,)).fetchone()
        )
    finally:
        baza.close()


def test_kartoteka_spolki_popraw_podstawe_wlacza_sie_po_zmianie_zaznaczenia(qtbot, watek_z_umowa, monkeypatch):
    """Uwaga z recenzji 20: kartoteka spółki ma „Popraw podstawę z etatu…”. Test zmienia zaznaczenie okna: najpierw
    wiersz 0 (2026-07), potem wiersz 1 (2026-01), i za każdym razem przycisk musi być włączony. Każda zmiana wiersza
    czyta `self._zajety`; bez przypisania w `_ustaw_zajety` pierwsza zmiana rzucała AttributeError i przycisk zostawał
    wyszarzony. Rachunek: okno A 2026-01..2026-06 za 4000,00, okno B od 2026-07 bez końca za 4806,00. Poprawka
    zaznaczonego okna A na 4100,00 zmienia tylko A."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    _podstawa_pracownika(sciezka_bazy, od="2026-01", do="2026-06", kwota="4000.00")
    _podstawa_pracownika(sciezka_bazy, od="2026-07", do=None, kwota="4806.00")
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_podstaw.rowCount() == 2, timeout=5000)

    ekran._tabela_podstaw.selectRow(0)
    assert ekran._przycisk_popraw_podstawe.isEnabled()
    ekran._tabela_podstaw.selectRow(1)
    assert ekran._zaznaczona_podstawa().miesiac_od == "2026-01"
    assert ekran._przycisk_popraw_podstawe.isEnabled()
    assert ekran._przycisk_usun_podstawe.isEnabled()

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(PoprawPodstaweEtatuDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(PoprawPodstaweEtatuDialog, "miesiac_od", lambda self: "2026-01")
    monkeypatch.setattr(PoprawPodstaweEtatuDialog, "miesiac_do", lambda self: "2026-06")
    monkeypatch.setattr(PoprawPodstaweEtatuDialog, "kwota", lambda self: "4100,00")
    monkeypatch.setattr(PoprawPodstaweEtatuDialog, "potwierdzam_korekte_dra", lambda self: False)
    ekran._popraw_podstawe()

    qtbot.waitUntil(
        lambda: _podstawy_w_bazie(sciezka_bazy)
        == [("2026-01", "2026-06", "4100.00"), ("2026-07", None, "4806.00")],
        timeout=5000,
    )


def test_kartoteka_spolki_usun_podstawe_usuwa_zaznaczone_okno(qtbot, watek_z_umowa, monkeypatch):
    """Uwaga z recenzji 20: „Usuń podstawę z etatu…” w kartotece spółki usuwa zaznaczone okno. Rachunek: jedno okno
    od 2026-07 bez końca; po zatwierdzeniu w bazie nie ma żadnego okna podstawy."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    _podstawa_pracownika(sciezka_bazy, od="2026-07", do=None, kwota="4806.00")
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_podstaw.rowCount() == 1, timeout=5000)
    ekran._tabela_podstaw.selectRow(0)
    assert ekran._przycisk_usun_podstawe.isEnabled()

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(UsunPodstaweEtatuDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(UsunPodstaweEtatuDialog, "potwierdzam_korekte_dra", lambda self: False)
    ekran._usun_podstawe()

    qtbot.waitUntil(lambda: _podstawy_w_bazie(sciezka_bazy) == [], timeout=5000)


def test_kartoteka_spolki_popraw_osobe_zmienia_nazwisko_bez_pesel(qtbot, watek_z_umowa, monkeypatch):
    """Uwaga z recenzji 20: spółka poprawia imię i nazwisko w kartotece przez ten sam adapter co profil. Rachunek:
    pracownik z PESEL 90010100009 po poprawie ma nazwisko Nowak, a PESEL zostaje."""
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_popraw_osobe.isEnabled(), timeout=5000)

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(PoprawOsobeDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(PoprawOsobeDialog, "imie", lambda self: "Jan")
    monkeypatch.setattr(PoprawOsobeDialog, "nazwisko", lambda self: "Nowak")
    ekran._popraw_osobe()

    qtbot.waitUntil(lambda: _osoba_w_bazie(sciezka_bazy) == ("Nowak", PESEL_PRACOWNIKA), timeout=5000)

