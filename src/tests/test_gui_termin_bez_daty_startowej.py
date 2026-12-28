"""Termin płatności w oknie NIE MA wartości początkowej — reguła twarda 5.

## Defekt, który ten plik zamyka

Trzy pola „Termin płatności" startowały dzisiejszą datą (`QDateEdit
(QDate.currentDate)`): w obu dialogach dekretacji i w kreatorze
faktury. Skutek był NIEWIDOCZNY dla testów warstwy usług, bo usługa
dostawała poprawną datę i nie miała czego odmówić — a jednak była to
wartość, której właściciel nigdy nie podał:

* wiersz poleceń w tych samych miejscach ODMAWIA bez `--termin`
  (`faktury wystaw`, `faktury dokoncz-ksiegowanie`, `ksiegi dekret
  sprzedaz|zakup`), więc okno i CLI odpowiadały inaczej na to samo
  pytanie — reguła twarda 4 złamana po stronie okna;
* termin wyznacza datę WYMAGALNOŚCI rozrachunku (`ksiegi.rozrachunki`),
  a dzisiejsza data znaczy „płatne natychmiast": rozrachunek stawał się
  przeterminowany w dniu dekretu.

## Kreator: JDG tak samo jak spółka

W kreatorze pole terminu jest puste w obu torach. JDG nie ma blokady wysyłki
(CLI też jej nie ma), a brak wyboru daje fakturę bez `Platnosc/TerminPlatnosci`.

MUTACJA-DOWOD (cele, każdy do zmierzenia osobno):
  1. `dialogi_ksef.ZadekretujFaktureSprzedazyDialog` — powrót do
     `QDateEdit(QDate.currentDate)` czerwieni
     `test_dialog_dekretacji_sprzedazy_startuje_bez_terminu`.
  2. To samo w `ZadekretujFaktureZakupuDialog` — czerwieni
     `test_dialog_dekretacji_zakupu_startuje_bez_terminu`.
  3. `kreator_faktury._wystaw` — usunięcie blokady wysyłki czerwieni
     `test_kreator_spolki_nie_wysyla_faktury_bez_terminu`.
  4. `kreator_faktury.KreatorFakturyDialog` — powrót do `QDateEdit(QDate.currentDate())`
     w torze JDG czerwieni `test_kreator_jdg_ma_pole_terminu_bez_daty_startowej`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtCore import QDate, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from eliczydlo.core import config as core_config
from eliczydlo.gui.dialogi_ksef import (
    DokonczenieKsiegowaniaDialog,
    ZadekretujFaktureSprzedazyDialog,
    ZadekretujFaktureZakupuDialog,
)
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksef.widok import WierszFakturyZakupu
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

ROK = 2027
_START = date(ROK, 1, 1)
_WYBRANY = date(ROK, 3, 24)


def _ok(dialog) -> bool:
    return dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok).isEnabled()


# --- samo pole ---------------------------------------------------------


def test_pole_daty_startuje_puste_i_zwraca_none(qapp):
    """Kontrakt `PoleDatyBezWartosciPoczatkowej`: dopóki nikt nie wybrał,
    `wartosc` zwraca `None` — a nie dzisiejszą datę pod inną nazwą."""
    pole = PoleDatyBezWartosciPoczatkowej()
    assert pole.wybrano() is False
    assert pole.wartosc() is None
    assert pole.text() == "— wybierz datę —", (
        "puste pole ma to POKAZAĆ; data w polu, której nikt nie wpisał, "
        "wygląda dla właściciela jak jego własna odpowiedź"
    )

    pole.setDate(QDate(ROK, 3, 24))
    assert pole.wybrano() is True
    assert pole.wartosc() == _WYBRANY


def test_puste_pole_nie_przesuwa_sie_strzalka_ani_kolkiem(qtbot):
    """Krok z pustego pola dawał 02.01.1900, czyli `wybrano()` zwracało True, a usługa dostawała datę,
    której właściciel nie podał. Ani klawisz, ani kółko nie mogą ruszyć pustego pola."""
    pole = PoleDatyBezWartosciPoczatkowej()
    qtbot.addWidget(pole)

    qtbot.keyClick(pole, Qt.Key.Key_Up)
    assert pole.wybrano() is False
    assert pole.wartosc() is None

    kolko = QWheelEvent(
        QPointF(3, 3), QPointF(3, 3), QPoint(0, 0), QPoint(0, 120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False,
    )
    QApplication.sendEvent(pole, kolko)
    assert pole.wybrano() is False
    assert pole.wartosc() is None


def test_wybrana_data_dalej_reaguje_na_krok(qtbot):
    """Blokada dotyczy tylko pustego pola: po wyborze krok nadal zmienia datę."""
    pole = PoleDatyBezWartosciPoczatkowej()
    qtbot.addWidget(pole)
    pole.setDate(QDate(ROK, 3, 24))

    qtbot.keyClick(pole, Qt.Key.Key_Up)
    assert pole.wybrano() is True
    assert pole.wartosc() != _WYBRANY


def test_kalendarz_pustego_pola_otwiera_sie_na_biezacym_miesiacu(qtbot):
    """Qt ustawia stronę kalendarza na wybranej dacie, a w pustym polu to 1900 rok, więc popup pokazywał styczeń 1900.
    Kalendarz ma się otwierać na bieżącym miesiącu, a pole zostaje puste: otwarcie kalendarza nie jest wyborem.
    Na starym kodzie `yearShown()` daje 1900 i ta asercja pada.
    """
    pole = PoleDatyBezWartosciPoczatkowej()
    qtbot.addWidget(pole)
    kalendarz = pole.calendarWidget()
    assert kalendarz is not None
    kalendarz.setWindowFlag(Qt.WindowType.Popup)
    kalendarz.show()

    dzis = QDate.currentDate()
    assert kalendarz.yearShown() == dzis.year()
    assert kalendarz.monthShown() == dzis.month()
    assert pole.wartosc() is None


# --- dialogi dekretacji ------------------------------------------------


def test_dialog_dekretacji_sprzedazy_startuje_bez_terminu(qapp):
    """`Zadekretuj` (sprzedaż) — dwa pola, oba bez wartości początkowej,
    przycisk wyłączony aż do kompletu."""
    dialog = ZadekretujFaktureSprzedazyDialog("FV/2027/1", "1230.00")
    assert dialog._data_termin.wartosc() is None
    assert not _ok(dialog)

    dialog._pole_konto_przychodu.setText("700")
    assert not _ok(dialog), "samo konto nie wystarczy — termin dalej nie jest podany"

    dialog._data_termin.setDate(QDate(ROK, 3, 24))
    assert _ok(dialog)
    assert dialog.termin() == _WYBRANY


def test_dialog_dekretacji_zakupu_startuje_bez_terminu(qapp):
    """To samo dla zakupu — pole terminu dołącza do trzech pól
    podatkowych, które zostawiło bez domyślników."""
    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-1",
        numer_faktury="FZ 7/2027",
        sprzedawca_nip="1111111111",
        sprzedawca_nazwa="Dostawca sp. j.",
        data_wystawienia=_START.isoformat(),
        data_trwalego_zapisu=_START.isoformat(),
        netto=Decimal("1000.00"),
        vat=Decimal("230.00"),
        brutto=Decimal("1230.00"),
        status_walidacji_xsd="ok",
        status_ksiegowania="niezaksiegowana",
        status_opis="do zaksięgowania",
        sciezka_xml="zakup.xml",
        mozna_zaksiegowac=True,
    )
    dialog = ZadekretujFaktureZakupuDialog(wiersz)
    assert dialog._data_termin.wartosc() is None
    assert not _ok(dialog)

    dialog._pole_konto_kosztu.setText("402")
    dialog._combo_odliczenie.setCurrentIndex(1)
    dialog._combo_srodek_trwaly.setCurrentIndex(2)
    assert not _ok(dialog), "trzy odpowiedzi podatkowe bez terminu to nadal brak kompletu"

    dialog._data_termin.setDate(QDate(ROK, 3, 24))
    assert _ok(dialog)
    assert dialog.termin() == _WYBRANY


def test_dialog_dekretacji_zakupu_nie_zgaduje_odliczenia_ani_srodka(qapp):
    """C105#2. Program nie zgaduje (reguła 5): prawo do odliczenia i środek trwały startują bez wyboru, a każde
    z tych pól blokuje przycisk osobno, nawet gdy konto i termin są podane. Liczby: dwa pola bez wyboru,
    przycisk wyłączony; po wyborze samego odliczenia nadal wyłączony; dopiero po obu wybranych włącza się."""
    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-1",
        numer_faktury="FZ 7/2027",
        sprzedawca_nip="1111111111",
        sprzedawca_nazwa="Dostawca sp. j.",
        data_wystawienia=_START.isoformat(),
        data_trwalego_zapisu=_START.isoformat(),
        netto=Decimal("1000.00"),
        vat=Decimal("230.00"),
        brutto=Decimal("1230.00"),
        status_walidacji_xsd="ok",
        status_ksiegowania="niezaksiegowana",
        status_opis="do zaksięgowania",
        sciezka_xml="zakup.xml",
        mozna_zaksiegowac=True,
    )
    dialog = ZadekretujFaktureZakupuDialog(wiersz)
    dialog._pole_konto_kosztu.setText("402")
    dialog._data_termin.setDate(QDate(ROK, 3, 24))

    assert dialog._combo_odliczenie.currentData() is None
    assert dialog._combo_srodek_trwaly.currentData() is None
    assert not _ok(dialog)

    dialog._combo_odliczenie.setCurrentIndex(1)
    assert not _ok(dialog), "bez środka trwałego przycisk nadal wyłączony"

    dialog._combo_srodek_trwaly.setCurrentIndex(2)
    assert _ok(dialog)


def test_dialog_dekretacji_zakupu_zaliczkowy_bez_konta_kosztu(qapp):
    """ZAL nie ma konta kosztu: z samym kontem zaliczek przycisk jest czynny, puste konto kosztu wychodzi jako
    `None`, a zaliczki do rozliczenia jako krotka id. Dane fikcyjne: konto zaliczek 221, zaliczki 7 i 9 („7, 9”).
    Przed poprawką przycisk wymagał konta kosztu."""
    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-1",
        numer_faktury="FZ 7/2027",
        sprzedawca_nip="1111111111",
        sprzedawca_nazwa="Dostawca sp. j.",
        data_wystawienia=_START.isoformat(),
        data_trwalego_zapisu=_START.isoformat(),
        netto=Decimal("1000.00"),
        vat=Decimal("230.00"),
        brutto=Decimal("1230.00"),
        status_walidacji_xsd="ok",
        status_ksiegowania="niezaksiegowana",
        status_opis="do zaksięgowania",
        sciezka_xml="zakup.xml",
        mozna_zaksiegowac=True,
    )
    dialog = ZadekretujFaktureZakupuDialog(wiersz)
    dialog._pole_konto_zaliczek.setText("221")
    dialog._combo_odliczenie.setCurrentIndex(1)
    dialog._combo_srodek_trwaly.setCurrentIndex(2)
    dialog._data_termin.setDate(QDate(ROK, 3, 24))

    assert _ok(dialog)
    assert dialog.konto_kosztu() is None
    assert dialog.konto_zaliczek() == "221"
    dialog._pole_zaliczki.setText("7, 9")
    assert dialog.zaliczki() == (7, 9)


def test_dialog_dokonczenia_dekretacji_startuje_bez_terminu(qapp):
    """Dialog: „Dokończ księgowanie" w
    torze ksiąg pyta o termin, zamiast go podstawić."""
    dialog = DokonczenieKsiegowaniaDialog("FV/2027/1")
    assert not _ok(dialog)

    dialog._data_termin.setDate(QDate(ROK, 3, 24))
    assert _ok(dialog)
    assert dialog.termin() == _WYBRANY


# --- kreator faktury: tor ksiąg zmieniony, tor KPiR nie ----------------


def _podmiot(tmp_path: Path, forma: str, rejestr: Path):
    return inicjacja.zaloz_podmiot(
        tmp_path / f"firma-{forma}",
        kontekst=kontekst_testowy(reason="test pola terminu"),
        nip=NIP_TESTOWY,
        nazwa=f"Firma {forma}",
        data_rozpoczecia=_START,
        rejestr=rejestr,
        forma_prawna=forma,
    )


def _kreator(qtbot, pomost_zadan, wynik) -> tuple[KreatorFakturyDialog, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(srodowisko_domyslne="test")
    dialog = KreatorFakturyDialog(cfg, watek, stan, ROK)
    qtbot.addWidget(dialog)
    return dialog, watek


def test_kreator_spolki_ma_pole_terminu_bez_daty_startowej(
    qtbot, tmp_path, _rejestr_podmiotow_pod_tmp, pomost_zadan
):
    spolka = _podmiot(tmp_path, "sp_zoo", _rejestr_podmiotow_pod_tmp)
    dialog, watek = _kreator(qtbot, pomost_zadan, spolka)
    try:
        assert isinstance(dialog._termin_platnosci, PoleDatyBezWartosciPoczatkowej)
        assert dialog._termin_wybrany() is None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_kreator_jdg_ma_pole_terminu_bez_daty_startowej(
    qtbot, tmp_path, _rejestr_podmiotow_pod_tmp, pomost_zadan, zapadka_okien_bledu
):
    """JDG jak CLI bez `--termin`: pole startuje PUSTE, a brak wyboru to faktura bez terminu. Dzisiejsza data
    trafiałaby do FA(3) i do KSeF jako „płatne natychmiast". Blokady „Brak terminu płatności” w JDG nie ma,
    bo CLI jej w torze KPiR nie stosuje, więc wysyłka dochodzi do kontroli pozycji. Element `TerminPlatnosci`
    przy `termin_platnosci=None` nie powstaje: `test_faktury_fa3.test_faktura_bez_terminu_platnosci_nie_dodaje_elementu_platnosc`."""
    jdg = _podmiot(tmp_path, "jdg", _rejestr_podmiotow_pod_tmp)
    dialog, watek = _kreator(qtbot, pomost_zadan, jdg)
    try:
        assert isinstance(dialog._termin_platnosci, PoleDatyBezWartosciPoczatkowej)
        assert dialog._termin_platnosci.wybrano() is False
        assert dialog._termin_wybrany() is None

        dialog._pole_nip.setText("1111111111")
        dialog._pole_nazwa.setText("Gmina Testowa")
        dialog._pole_miejsce.setText("Gdańsk")
        dialog._przycisk_wystaw.click()
        assert [w.tytul for w in zapadka_okien_bledu.statyczne] == ["Brak pozycji"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_kreator_spolki_nie_wysyla_faktury_bez_terminu(
    qtbot, tmp_path, _rejestr_podmiotow_pod_tmp, pomost_zadan, zapadka_okien_bledu
):
    """Blokada stoi PRZED wysyłką, nie po niej.

    Kompozycja toru ksiąg (`wystaw_zadekretuj_i_zasil_rejestr`) odmówi
    bez terminu — ale dopiero PO wysłaniu faktury do KSeF, czego się nie
    cofa. Dowodem kolejności jest treść komunikatu: przy pustym terminie
    okno mówi o TERMINIE, a dopiero po jego wypełnieniu dochodzi do
    kontroli pozycji faktury."""
    spolka = _podmiot(tmp_path, "sp_zoo", _rejestr_podmiotow_pod_tmp)
    dialog, watek = _kreator(qtbot, pomost_zadan, spolka)
    try:
        dialog._pole_nip.setText("1111111111")
        dialog._pole_nazwa.setText("Gmina Testowa")
        dialog._pole_miejsce.setText("Gdańsk")

        dialog._przycisk_wystaw.click()
        tytuly = [w.tytul for w in zapadka_okien_bledu.statyczne]
        assert tytuly == ["Brak terminu płatności"], (
            f"okno spółki miało zatrzymać wysyłkę na terminie; zobaczyło: {tytuly}"
        )
        assert list(zapadka_okien_bledu) == [], "to nie jest błąd domenowy z wątku"

        dialog._termin_platnosci.setDate(QDate(ROK, 3, 24))
        dialog._przycisk_wystaw.click()
        assert [w.tytul for w in zapadka_okien_bledu.statyczne] == [
            "Brak terminu płatności",
            "Brak pozycji",
        ], "po wypełnieniu terminu kreator ma iść dalej, do kontroli pozycji"
    finally:
        watek.zatrzymaj()
        watek.wait()
