"""Okno „Ryczałt": zaliczka, składka zdrowotna i roczne rozliczenie składki oraz flaga podmiotu
powiązanego w formularzu przychodu. Okno woła te same funkcje co CLI (`klienci/polecenia.py`),
a tu sprawdzamy, że komunikaty pokazują liczby z usługi, a formularz oddaje flagę."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.gui.screens import ryczalt as ekran
from eliczydlo.uslugi.ryczalt import (
    RozliczenieZdrowotnejRyczaltu,
    SkladkaZdrowotnaRyczaltu,
    ZaliczkaRyczaltu,
)


def test_tekst_zaliczki_niesie_odliczenie_i_zaliczke():
    wynik = ZaliczkaRyczaltu(
        miesiac="2026-03",
        przychod=Decimal("1000.00"),
        odliczenie_zdrowotnej=Decimal("0.00"),
        zaliczka=Decimal("120.00"),
    )
    tekst = ekran.tekst_zaliczki(wynik)
    assert "Za 2026-03" in tekst
    assert "120,00" in tekst


def test_tekst_skladki_podaje_kwote_za_miesiac():
    wynik = SkladkaZdrowotnaRyczaltu(
        miesiac="2026-03",
        przychod_narastajaco=Decimal("1000.00"),
        skladka=Decimal("498.35"),
    )
    assert "498,35" in ekran.tekst_skladki(wynik)


def test_tekst_rocznej_pokazuje_doplate():
    wynik = RozliczenieZdrowotnejRyczaltu(
        rok=2026,
        miesiace=12,
        przychod_roku=Decimal("10000.00"),
        skladka_roczna=Decimal("5980.16"),
        zaplacona=Decimal("0.00"),
    )
    tekst = ekran.tekst_rocznej(wynik)
    assert "980,16" in tekst
    assert "ujemna oznacza nadpłatę" in tekst


def test_formularz_przychodu_oddaje_flage_podmiotu(qtbot):
    dialog = ekran._PrzychodDialog()
    qtbot.addWidget(dialog)
    assert dialog.podmiot_powiazany() is False
    dialog._podmiot.setChecked(True)
    assert dialog.podmiot_powiazany() is True


def test_dialog_miesiaca_zwraca_wpisany_tekst(qtbot):
    dialog = ekran._MiesiacDialog("Zaliczka")
    qtbot.addWidget(dialog)
    dialog._miesiac.setText(" 2026-03 ")
    assert dialog.miesiac() == "2026-03"


def test_dialog_rocznej_zwraca_teksty_do_walidacji_w_usludze(qtbot):
    dialog = ekran._RocznaDialog(2026)
    qtbot.addWidget(dialog)
    assert dialog.rok() == "2026"
    dialog._miesiace.setText("12")
    assert dialog.miesiace() == "12"


def test_data_jest_dostepna_do_formularza(qtbot):
    dialog = ekran._PrzychodDialog()
    qtbot.addWidget(dialog)
    assert isinstance(dialog.data(), date)
