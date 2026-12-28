"""Panel „Zgłoszenia ZUS (KEDU 5.7)” na ekranie „Osoby i umowy” (tor OBA: JDG i spółka).

Prawdziwy `WatekBazy` i prawdziwa usługa `zgloszenie_zus`. JDG: ZUA właściciela zapisuje plik z okresu ubezpieczenia,
ZWUA bez daty końca tytułu to odmowa pod przyciskiem. Spółka i JDG: ZUA pracownika z umowy zapisuje plik KEDU i wpis
w dzienniku zdarzeń. ZPA nie jest oferowane: spółka z KRS zgłasza dane do US (NIP-8). PESEL jest zmyślony (dane testowe ZUS).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.gui.screens.kartoteka_placowa import EkranKartotekaPlacowa
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_gui_kartoteka_placowa import _wypelnij_umowe_w_oknie
from tests.test_gui_kartoteka_placowa import PESEL_PRACOWNIKA
from tests.test_gui_kartoteka_placowa import _cfg as _cfg_kartoteki
from tests.test_gui_kartoteka_placowa import _zasiej_umowe_pracownika
from tests.test_gui_podatki_dra_kedu import PESEL_TESTOWY, _ekran

KRS_TESTOWY = "0000123456"


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


@pytest.fixture
def bez_okien(monkeypatch):
    """`pokaz_blad_domenowy` otwiera modalne okno; w teście tylko je liczymy."""
    okna: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: okna.append(self.text()) or 0)
    return okna


def _uzupelnij_dane_osoby(sciezka_bazy: Path) -> None:
    """ZUA wymaga nazwiska rodowego, obywatelstwa, zawodu, oddziału NFZ i adresu zameldowania."""
    baza = sqlite3.connect(sciezka_bazy)
    try:
        baza.execute(SQL_DANE_OSOBY)
        baza.commit()
    finally:
        baza.close()


def _kartoteka_z_umowa(qtbot, tmp_path: Path, pomost_zadan, zamknij_watek, forma: str):
    """Ekran „Osoby i umowy” z jedną umową pracownika (kod 011000) w podanej formie prawnej."""
    cfg = _cfg_kartoteki(tmp_path, forma)
    cfg.dane_surowe["spolka"] = {"krs": KRS_TESTOWY}
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    _uzupelnij_dane_osoby(sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: len(ekran._umowy) == 1, timeout=10000)
    return cfg, ekran, sciezka_bazy


def _dziennik_zgloszen(sciezka_bazy: Path) -> list[dict]:
    baza = sqlite3.connect(sciezka_bazy)
    try:
        return [
            json.loads(dane)
            for (dane,) in baza.execute(
                "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'zgloszenie_zus_zapisane' ORDER BY id"
            )
        ]
    finally:
        baza.close()


def test_lista_przyczyn_w_oknie_pokazuje_znaczenie_kodu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Kod 500 to zgon: w oknie opcja może pokazać znaczenie. Przed poprawką opcja miała tylko numer kodu."""
    cfg, watek, _podatki, _sciezka_bazy = _ekran(
        qtbot, tmp_path, pomost_zadan, zakres=("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
    )
    zamknij_watek.append(watek)
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    panel = ekran.panel_zgloszenia_zus

    wiersz = panel._wybor_przyczyny.findData("500")
    assert wiersz != -1
    assert panel._wybor_przyczyny.itemText(wiersz) == "kod 500: zgon"


def test_zua_wlasciciela_zapisuje_plik_i_pokazuje_sciezke_sha256_i_wydruk_bez_peselu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    # Właściciel ze składkami społecznymi zgłasza się ZUA; sama zdrowotna dałaby ZZA.
    cfg, watek, _podatki, sciezka_bazy = _ekran(
        qtbot, tmp_path, pomost_zadan, zakres=("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
    )
    zamknij_watek.append(watek)
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)
    assert panel._wybor_osoby.itemData(0) == "wlasciciel"
    assert panel._wybor_rodzaju.findData("ZPA") == -1, "ZPA nie jest oferowane na tym ekranie"
    assert panel._wybor_przyczyny.isHidden()
    _uzupelnij_dane_osoby(sciezka_bazy)

    # Zasłona wczytywania wyłącza całą kartotekę: klik wcześniej nic nie zleca.
    qtbot.waitUntil(panel._przycisk.isEnabled, timeout=10000)
    panel._przycisk.click()
    # Przycisk wraca do stanu aktywnego dopiero po wyniku albo odmowie. Asercja niesie tekst okna, więc ślad mówi, czemu zapis nie powstał.
    qtbot.waitUntil(panel._przycisk.isEnabled, timeout=10000)
    assert panel.ostatni_plik is not None, panel._komunikat.text()

    plik = cfg.sciezka("eksport") / "ZUA-wlasciciel-2026-07-14-051000.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel._sha256.text() == f"SHA-256: {sha}"
    tekst = panel._wydruk.toPlainText()
    assert tekst == polecenia.wydruk_kontrolny_zgloszenia_zus(panel.ostatni_plik)
    assert "ZUA (KEDU 5.7)" in tekst and "kod tytułu 05 10 00" in tekst and sha in tekst
    assert "termin zgłoszenia: 2026-07-21" in tekst
    assert PESEL_TESTOWY not in tekst and "Platnikowy" not in tekst
    assert panel._komunikat.text().startswith("Plik zapisany i zwalidowany")
    assert panel._przycisk.isEnabled()
    assert _dziennik_zgloszen(sciezka_bazy) == [
        {
            "rodzaj": "ZUA",
            "plik": "ZUA-wlasciciel-2026-07-14-051000.xml",
            "sha256": sha,
            "kod_tytulu": "051000",
            "data": "2026-07-14",
            "termin": "2026-07-21",
        }
    ]


def test_zwua_bez_daty_konca_tytulu_pokazuje_odmowe_bez_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    cfg, watek, _podatki, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)
    panel._wybor_rodzaju.setCurrentIndex(panel._wybor_rodzaju.findData("ZWUA"))
    assert not panel._wybor_przyczyny.isHidden()
    panel._wybor_przyczyny.setCurrentIndex(panel._wybor_przyczyny.findData("100"))

    # Zasłona wczytywania wyłącza całą kartotekę: klik wcześniej nic nie zleca.
    qtbot.waitUntil(panel._przycisk.isEnabled, timeout=10000)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: "nie powstało" in panel._komunikat.text(), timeout=10000)

    assert "nie ma daty końca" in panel._komunikat.text()
    assert panel.ostatni_plik is None and panel._wydruk.isHidden()
    assert panel._przycisk.isEnabled()
    assert len(bez_okien) == 1
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))
    assert _dziennik_zgloszen(sciezka_bazy) == []


def test_lista_osob_dodaje_umowy_z_kodem_tytulu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    cfg, watek, _podatki, _sciezka = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    panel = ekran.panel_zgloszenia_zus
    # Lista z ekranu może jeszcze wejść po tym teśćcie; czekamy, aż wejście, żeby ja nadpisać własną.
    qtbot.waitUntil(lambda: not ekran._oczekiwane, timeout=10000)

    panel.ustaw_osoby(
        [
            SimpleNamespace(id=7, imie="Anna", nazwisko="Testowa", kod_tytulu="011000"),
            SimpleNamespace(id=8, imie="Piotr", nazwisko="Bez", kod_tytulu=None),
        ]
    )

    # Właściciel i wspólnik są zawsze pierwsze (indeksy 0 i 1), umowy z kodem tytułu idą za nimi.
    assert panel._wybor_osoby.count() == 3
    assert panel._wybor_osoby.findData(7) == 2
    assert panel._wybor_osoby.findData(8) == -1, "nieodpłatne powołanie nie ma kodu tytułu"
    assert "umowa nr 7, kod 011000" in panel._wybor_osoby.itemText(2)


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_zua_pracownika_zapisuje_plik_i_wpis_dziennika_w_obu_formach(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, forma
):
    """Pracownik z umowy: plik KEDU 5.7 z kodem tytułu 011000 i wpis `zgloszenie_zus_zapisane` z tym samym SHA-256."""
    cfg, ekran, sciezka_bazy = _kartoteka_z_umowa(qtbot, tmp_path, pomost_zadan, zamknij_watek, forma)
    panel = ekran.panel_zgloszenia_zus
    umowa_id = ekran._umowy[0].id
    qtbot.waitUntil(lambda: panel._wybor_osoby.findData(umowa_id) != -1, timeout=10000)

    panel._wybor_osoby.setCurrentIndex(panel._wybor_osoby.findData(umowa_id))
    # Zasłona wczytywania wyłącza całą kartotekę: klik wcześniej nic nie zleca.
    qtbot.waitUntil(panel._przycisk.isEnabled, timeout=10000)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)

    plik = cfg.sciezka("eksport") / f"ZUA-umowa-{umowa_id}-2026-01-01-011000.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel.ostatni_plik.sciezka == plik and panel.ostatni_plik.sha256 == sha
    tekst = panel._wydruk.toPlainText()
    assert "kod tytułu 01 10 00" in tekst
    assert PESEL_PRACOWNIKA not in tekst and "Testowa" not in tekst
    assert _dziennik_zgloszen(sciezka_bazy) == [
        {
            "rodzaj": "ZUA",
            "plik": plik.name,
            "sha256": sha,
            "kod_tytulu": "011000",
            "data": "2026-01-01",
            "termin": "2026-01-08",
        }
    ]


def test_zpa_w_jdg_nie_jest_na_liscie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg, ekran, _sciezka = _kartoteka_z_umowa(qtbot, tmp_path, pomost_zadan, zamknij_watek, "jdg")
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)

    assert panel._wybor_rodzaju.findData("ZPA") == -1, "ZPA tylko w spółce"


def test_zpa_w_spolce_z_krs_nie_jest_na_liscie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Spółka z KRS zgłasza dane do US (NIP-8), a nie ZPA do ZUS: panel nie oferuje rodzaju ZPA.
    _cfg, ekran, _sciezka = _kartoteka_z_umowa(qtbot, tmp_path, pomost_zadan, zamknij_watek, "sp_zoo")
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)

    assert panel._wybor_rodzaju.findData("ZPA") == -1


def _kartoteka_bez_umowy(qtbot, tmp_path: Path, pomost_zadan, zamknij_watek, forma: str):
    """Ekran „Osoby i umowy” bez żadnej osoby w kartotece, zbudowany PRZED dodaniem umowy."""
    cfg = _cfg_kartoteki(tmp_path, forma)
    cfg.dane_surowe["spolka"] = {"krs": KRS_TESTOWY}
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    zamknij_watek.append(watek)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: not ekran._oczekiwane, timeout=10000)
    return cfg, ekran, sciezka_bazy


def _osoby_w_panelu(panel) -> list[str]:
    return [panel._wybor_osoby.itemText(i) for i in range(panel._wybor_osoby.count())]


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_umowa_dodana_na_zbudowanym_ekranie_trafia_do_listy_osob_panelu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch, forma
):
    """Osoba dodana przyciskiem „+ Dodaj umowę” na ekranie, który już stoi, pojawia się w „Osoba” panelu ZUS
    bez ponownego uruchomienia programu. Umowa jest dodawana po zbudowaniu ekranu, nie przed nim."""
    _cfg, ekran, _sciezka = _kartoteka_bez_umowy(qtbot, tmp_path, pomost_zadan, zamknij_watek, forma)
    panel = ekran.panel_zgloszenia_zus
    assert not any("Anna Testowa" in tekst for tekst in _osoby_w_panelu(panel))

    _wypelnij_umowe_w_oknie(monkeypatch)
    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: any("Anna Testowa" in tekst for tekst in _osoby_w_panelu(panel)), timeout=10000)
    assert [t for t in _osoby_w_panelu(panel) if "Anna Testowa" in t] == [
        f"Anna Testowa, umowa nr {ekran._umowy[0].id}, kod 011000"
    ]


def test_umowa_dopisana_poza_ekranem_trafia_do_panelu_po_wejsciu_na_ekran(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    """Umowa zapisana do bazy poza tym ekranem (inny klient, kopia z serwera) trafia do listy osób panelu
    ZUS po wejściu na ekran, które woła `odswiez`. Bez tego lista zostaje z chwili budowy okna.
    Umowę zapisuje usługa `zapisz_umowe_placowa` na osobnym połączeniu, a ekran nie dostaje żadnego sygnału."""
    cfg, ekran, sciezka_bazy = _kartoteka_bez_umowy(qtbot, tmp_path, pomost_zadan, zamknij_watek, "jdg")
    panel = ekran.panel_zgloszenia_zus
    assert not any("Anna Testowa" in tekst for tekst in _osoby_w_panelu(panel))

    baza = db.polacz(sciezka_bazy)
    try:
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            baza,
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
    finally:
        baza.close()
    assert not any("Anna Testowa" in tekst for tekst in _osoby_w_panelu(panel)), "ekran czyta dopiero po wejściu"

    ekran.odswiez()

    qtbot.waitUntil(lambda: any("Anna Testowa" in tekst for tekst in _osoby_w_panelu(panel)), timeout=10000)
    assert [t for t in _osoby_w_panelu(panel) if "Anna Testowa" in t] == [
        f"Anna Testowa, umowa nr {ekran._umowy[0].id}, kod 011000"
    ]
