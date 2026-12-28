"""Okno: rachunek VAT (przycisk „Rachunek VAT…” na Skrzynce pracy).

Dialog wywołuje te same funkcje co CLI `podatki rachunek-vat` i strona (`klienci.polecenia`).
Testy sprawdzają wiersze w bazie i tabelę okna, a nie tylko stan kontrolek.

Liczby z przepisu: wniosek z 15.01.2027 ma termin postanowienia 16.03.2027 (60 dni, art. 108b ust. 3).
"""

from __future__ import annotations

import inspect
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_rachunek_vat, polecenia
from eliczydlo.gui.dialogi_rachunek_vat import (
    DialogObnizenie,
    DialogPostanowienie,
    DialogRachunekVat,
    DialogWniosekRachunekVat,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import rachunek_vat as uslugi_rachunek_vat
from tests.conftest import kontekst_testowy, oznacz_podmiot

_RACHUNEK_VAT = "PL61109010140000071219812874"
_RACHUNEK_ROZLICZENIOWY = "PL27114020040000300201355387"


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


@pytest.fixture(autouse=True)
def dzis_marzec_2027(monkeypatch):
    """Wnioski i postanowienia z 2027 roku nie mogą mieć daty z przyszłości: testy ustawiają dzień zamiast zegara."""
    monkeypatch.setattr(uslugi_rachunek_vat, "_dzis", lambda: date(2027, 3, 1))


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


def test_dialog_wniosku_oddaje_pola_pod_nazwami_adaptera_bez_wartosci_domyslnych(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_wniosek_rachunek_vat).parameters) - {"cfg", "conn", "kontekst"}
    dialog = DialogWniosekRachunekVat()
    qtbot.addWidget(dialog)

    assert set(dialog.wartosci()) == parametry
    assert set(dialog.wartosci().values()) == {""}


def test_dialog_postanowienia_bez_wyniku_nie_ma_wartosci_domyslnej(qtbot):
    dialog = DialogPostanowienie("Wniosek nr 1")
    qtbot.addWidget(dialog)

    assert dialog.wartosci() == {"data_postanowienia": "", "wynik": "", "kwota_przekazana": None}


def test_dialog_zaplaty_oddaje_pola_pod_nazwami_adaptera(qtbot):
    parametry = set(inspect.signature(polecenia.dodaj_obnizenie_zobowiazania_vat).parameters) - {
        "cfg",
        "conn",
        "kontekst",
    }
    dialog = DialogObnizenie()
    qtbot.addWidget(dialog)

    assert set(dialog.wartosci()) == parametry


def test_obnizenie_z_okna_startuje_z_miesiacem_ekranu(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Okno rachunku VAT otwarte z ekranu podaje miesiąc ekranu jako okres nowej zapłaty z rachunku."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek, okres="2026-10")
    qtbot.addWidget(okno)
    widziane: list[str] = []

    def _exec(self: DialogObnizenie) -> QDialog.DialogCode:
        widziane.append(self._okres.text())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(DialogObnizenie, "exec", _exec)
    okno._dodaj_obnizenie()
    assert widziane == ["2026-10"]


class _KontekstSpy:
    """Zamiast wątku bazy: zapamiętuje, które odczyty okno zleca, i przyjmuje każdy wynik."""

    def __init__(self) -> None:
        self.zlecone: list[str] = []

    def przyjmij(self, _id_polecenia: object) -> bool:
        return True

    def wyslij(self, _watek, id_polecenia: str, _funkcja, *, opis: str) -> None:
        self.zlecone.append(id_polecenia)


def test_po_zapisie_wniosku_i_postanowienia_okno_czyta_tylko_liste_wnioskow(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    """Zapis wniosku i postanowienia zmienia tylko listę wniosków, więc okno nie czyta listy obniżeń, która przy każdym
    wpisie zbiera pełne JPK. Po dodaniu i usunięciu obniżenia czyta obie listy. Liczby: dwa zapisy wniosku i postanowienia
    to dwa odczyty wniosków; dwa zapisy obniżenia to po dwa odczyty każdej listy.

    MUTACJA-DOWÓD: przed poprawką po każdym zapisie zlecono obie listy, więc asercja na `zlecone` pada."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)
    spy = _KontekstSpy()
    okno._kontekst = spy

    okno._wynik_gotowy("rachunek_vat_wniosek_dodaj", 1)
    okno._wynik_gotowy("rachunek_vat_postanowienie", None)
    assert spy.zlecone == ["rachunek_vat_wnioski_lista", "rachunek_vat_wnioski_lista"]

    spy.zlecone.clear()
    okno._wynik_gotowy("rachunek_vat_obnizenie_dodaj", uslugi_rachunek_vat.WynikObnizenia(id=1, uwaga=""))
    okno._wynik_gotowy("rachunek_vat_obnizenie_usun", "")
    assert spy.zlecone == ["rachunek_vat_wnioski_lista", "rachunek_vat_obnizenia_lista"] * 2


def test_wniosek_z_okna_zapisuje_wiersz_i_pokazuje_termin_postanowienia(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)

    def exec_(self: DialogWniosekRachunekVat) -> QDialog.DialogCode:
        self._rachunek_vat.setText(_RACHUNEK_VAT)
        self._na_rachunek.setText(_RACHUNEK_ROZLICZENIOWY)
        self._kwota.setText("5000")
        self._data_zlozenia.setText("2027-01-15")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogWniosekRachunekVat, "exec", exec_)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == "rachunek_vat_wniosek_dodaj",
    ):
        okno._przycisk_wniosek.click()
    qtbot.waitUntil(lambda: okno._wnioski.rowCount() == 1, timeout=10000)

    assert _zapytaj(cfg, "SELECT data_zlozenia, CAST(kwota AS REAL) FROM wniosek_rachunek_vat") == [
        ("2027-01-15", 5000.0)
    ]
    # 15.01.2027 + 60 dni = 16.03.2027 (art. 108b ust. 3 ustawy o VAT).
    assert okno._wnioski.item(0, 5).text() == "2027-03-16"
    assert okno._wnioski.item(0, 6).text() == "bez postanowienia"
    assert okno._przycisk_postanowienie.isEnabled() is False

    okno._wnioski.setCurrentCell(0, 0)
    assert okno._przycisk_postanowienie.isEnabled() is True


def test_postanowienie_z_okna_zamyka_wniosek_w_tabeli(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)

    def exec_wniosek(self: DialogWniosekRachunekVat) -> QDialog.DialogCode:
        self._rachunek_vat.setText(_RACHUNEK_VAT)
        self._na_rachunek.setText(_RACHUNEK_ROZLICZENIOWY)
        self._kwota.setText("5000")
        self._data_zlozenia.setText("2027-01-15")
        return QDialog.DialogCode.Accepted

    def exec_postanowienie(self: DialogPostanowienie) -> QDialog.DialogCode:
        self._data.setText("2027-03-01")
        self._wynik.setCurrentIndex(self._wynik.findData("zgoda"))
        self._kwota.setText("4000")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogWniosekRachunekVat, "exec", exec_wniosek)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_wniosek_dodaj"
    ):
        okno._przycisk_wniosek.click()
    qtbot.waitUntil(lambda: okno._wnioski.rowCount() == 1, timeout=10000)

    okno._wnioski.setCurrentCell(0, 0)
    monkeypatch.setattr(DialogPostanowienie, "exec", exec_postanowienie)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_postanowienie"
    ):
        okno._przycisk_postanowienie.click()
    qtbot.waitUntil(lambda: okno._wnioski.item(0, 6).text() == "zgoda", timeout=10000)

    assert okno._wnioski.item(0, 7).text() == "4000"
    assert _zapytaj(cfg, "SELECT wynik FROM wniosek_rachunek_vat") == [("zgoda",)]


def test_usuniecie_wpisu_obnizenia_z_okna_usuwa_go_z_bazy(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Błędny wpis obniżenia (Z wpisane 100000 zamiast 10000) da się usunąć z okna: przycisk działa na
    zaznaczonym wierszu, po potwierdzeniu woła tę samą usługę co CLI i wpis znika z bazy."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)

    def exec_dodaj(self: DialogObnizenie) -> QDialog.DialogCode:
        self._okres.setText("2027-01")
        self._zobowiazanie.setText("100000")
        self._data_zaplaty.setText("2027-02-15")
        self._stopa.setText("5,75")
        self._zrodlo.setText("komunikat NBP z 11.02.2027")
        self._w_calosci.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogObnizenie, "exec", exec_dodaj)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_obnizenie_dodaj"
    ):
        okno._przycisk_obnizenie.click()
    qtbot.waitUntil(lambda: okno._obnizenia.rowCount() == 1, timeout=10000)
    assert okno._przycisk_usun_obnizenie.isEnabled() is False

    okno._obnizenia.setCurrentCell(0, 0)
    assert okno._przycisk_usun_obnizenie.isEnabled() is True

    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_obnizenie_usun"
    ):
        okno._przycisk_usun_obnizenie.click()
    qtbot.waitUntil(lambda: okno._obnizenia.rowCount() == 0, timeout=10000)

    assert _zapytaj(cfg, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(0,)]


def _obnizenie_w_oknie(monkeypatch, *, w_calosci: bool) -> None:
    """Wypełnia dialog zapłaty z rachunku VAT jak właściciel: Z 100 000 zł, zapłata 15.02.2027, okres 01.2027."""

    def exec_dodaj(self: DialogObnizenie) -> QDialog.DialogCode:
        self._okres.setText("2027-01")
        self._zobowiazanie.setText("100000")
        self._data_zaplaty.setText("2027-02-15")
        self._stopa.setText("5,75")
        self._zrodlo.setText("komunikat NBP z 11.02.2027")
        self._w_calosci.setChecked(w_calosci)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(DialogObnizenie, "exec", exec_dodaj)


def test_obnizenie_z_okna_zapisuje_wiersz_z_policzonym_s(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Obniżenie S dla Z = 100 000 zł, r = 5,75 %, zapłata 15.02.2027, termin 25.02.2027. Dni n liczy się od dnia
    obciążenia bez niego, włącznie z terminem: n = 10. S = 100 000 x 0,0575 x 10 / 360 = 159,72 zł, czyli 160 zł
    po zaokrągleniu do pełnych złotych (art. 108d ust. 1 i 2 ustawy o VAT)."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    # P_51 z ewidencji liczy się tylko przy znanym P_39: jawne zero za 2027-01 (brak nadwyżki).
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2027-01", "0", kontekst=kontekst_testowy())
    finally:
        conn.close()
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)
    _obnizenie_w_oknie(monkeypatch, w_calosci=True)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_obnizenie_dodaj"
    ):
        okno._przycisk_obnizenie.click()
    qtbot.waitUntil(lambda: okno._obnizenia.rowCount() == 1, timeout=10000)

    assert _zapytaj(
        cfg,
        "SELECT okres, CAST(zobowiazanie AS REAL), data_zaplaty, termin, dni, CAST(obnizenie AS REAL) "
        "FROM obnizenie_zobowiazania_vat",
    ) == [("2027-01", 100000.0, "2027-02-15", "2027-02-25", 10, 160.0)]
    # Z 100 000 zł nie zgadza się z P_51 z ewidencji (0 zł, bez sprzedaży i zakupów), więc wpis jest do przeliczenia
    # (`ObnizenieVat.nieaktualne`, commit d63668b49). Dopisek pokazuje tę kwotę, a nie P_51 z deklaracji, której nie ma.
    assert okno._obnizenia.item(0, 0).text() == "2027-01 (do przeliczenia: P_51 0 zł)"
    assert Decimal(okno._obnizenia.item(0, 1).text()) == Decimal("100000")
    assert okno._obnizenia.item(0, 2).text() == "2027-02-15"
    assert okno._obnizenia.item(0, 3).text() == "2027-02-25"
    assert okno._obnizenia.item(0, 4).text() == "10"
    assert Decimal(okno._obnizenia.item(0, 7).text()) == Decimal("160")


def test_obnizenie_bez_potwierdzenia_calosci_odmawia_bez_wiersza(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Obniżenie przysługuje tylko przy całej zapłacie z rachunku VAT. Bez tego potwierdzenia usługa odmawia:
    wiersz nie powstaje, tabela zostaje pusta, a okno pisze „Nie wykonano.” i pokazuje powód."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)
    odmowy: list[str] = []
    monkeypatch.setattr(
        dialogi_rachunek_vat, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek))
    )
    _obnizenie_w_oknie(monkeypatch, w_calosci=False)

    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=10000, check_params_cb=lambda i, _w: i == "rachunek_vat_obnizenie_dodaj"
    ):
        okno._przycisk_obnizenie.click()
    qtbot.waitUntil(lambda: okno._komunikat.text().startswith("Nie wykonano."), timeout=10000)

    assert len(odmowy) == 1
    assert "przysługuje tylko, gdy całe zobowiązanie" in odmowy[0]
    assert okno._obnizenia.rowCount() == 0
    assert _zapytaj(cfg, "SELECT COUNT(*) FROM obnizenie_zobowiazania_vat") == [(0,)]


def test_odmowa_usuniecia_obnizenia_wraca_do_okna_z_komunikatem(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Usunięcie wpisu obniżenia, którego już nie ma (usunięto go w CLI albo na stronie), wraca odmową do tego okna:
    „Nie wykonano.” z powodem. Bez trasy błędu dla `_POL_USUN_OBNIZENIE` odmowę przejmowało okno główne, a dialog
    zostawał z niezdjętą pozycją kolejki i bez komunikatu."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    okno = DialogRachunekVat(cfg, watek)
    qtbot.addWidget(okno)
    odmowy: list[str] = []
    monkeypatch.setattr(
        dialogi_rachunek_vat, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek))
    )
    monkeypatch.setattr(okno._kontekst, "przyjmij", lambda _id: True)

    watek.router_bledow.obsluz(
        dialogi_rachunek_vat._POL_USUN_OBNIZENIE,
        ValueError("Nie ma wpisu obniżenia nr 99."),
    )

    assert okno._komunikat.text().startswith("Nie wykonano.")
    assert "Nie ma wpisu obniżenia nr 99." in okno._komunikat.text()
    assert len(odmowy) == 1
