"""Okno „Ryczałt": zaliczka, składka zdrowotna i roczne rozliczenie składki oraz flaga podmiotu
powiązanego w formularzu przychodu. Okno woła te same funkcje co CLI (`klienci/polecenia.py`),
a tu sprawdzamy, że komunikaty pokazują liczby z usługi, a formularz oddaje flagę."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens import ryczalt as ekran
from eliczydlo.uslugi.ryczalt import (
    RozliczenieZdrowotnejRyczaltu,
    SkladkaZdrowotnaRyczaltu,
    ZaliczkaKwartalnaRyczaltu,
    ZaliczkaRyczaltu,
)


def test_tekst_zaliczki_niesie_odliczenie_i_zaliczke():
    wynik = ZaliczkaRyczaltu(
        miesiac="2026-03",
        przychod=Decimal("1000.00"),
        odliczenie_zdrowotnej=Decimal("0.00"),
        podatek=Decimal("120.00"),
        zaliczka=Decimal("120.00"),
    )
    tekst = ekran.tekst_zaliczki(wynik)
    assert "Za 2026-03" in tekst
    assert "120,00" in tekst
    assert "odliczenie 50 % składki zdrowotnej" in tekst


def test_tekst_zaliczki_czyta_udzial_odliczenia_z_rejestru(monkeypatch: pytest.MonkeyPatch):
    """Procent w oknie idzie z rejestru: zmieniony wpis w rejestrze zmienia tekst, bez zmiany ekranu."""
    from dataclasses import replace

    from eliczydlo.podatki import rejestr_regul

    zmienione = tuple(
        replace(r, wartosc=Decimal("0.4")) if r.klucz == rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    wynik = ZaliczkaRyczaltu(
        miesiac="2026-03",
        przychod=Decimal("1000.00"),
        odliczenie_zdrowotnej=Decimal("0.00"),
        podatek=Decimal("120.00"),
        zaliczka=Decimal("120.00"),
    )
    assert "odliczenie 40 % składki zdrowotnej" in ekran.tekst_zaliczki(wynik)


def test_tekst_skladki_podaje_kwote_za_miesiac():
    wynik = SkladkaZdrowotnaRyczaltu(
        miesiac="2026-03",
        przychod_narastajaco=Decimal("1000.00"),
        przychod_do_progu=Decimal("1000.00"),
        podstawa=Decimal("5537.18"),
        stopa=Decimal("0.09"),
        skladka=Decimal("498.35"),
    )
    assert "498,35" in ekran.tekst_skladki(wynik)


def test_tekst_rocznej_pokazuje_doplate():
    wynik = RozliczenieZdrowotnejRyczaltu(
        rok=2026,
        miesiace=12,
        przychod_roku=Decimal("10000.00"),
        przychod_do_progu=Decimal("10000.00"),
        skladka_roczna=Decimal("5980.16"),
        zaplacona=Decimal("5000.00"),
    )
    tekst = ekran.tekst_rocznej(wynik)
    # 5 980,16 zł składki minus 5 000,00 zł wpłat: dopłata 980,16 zł. Sama liczba „980,16” jest też w „5980,16”.
    assert "składka roczna 5980,16 zł" in tekst
    assert "dopłata 980,16 zł" in tekst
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


def test_dialog_pit28_zwraca_rok_jako_tekst(qtbot):
    dialog = ekran._PitDialog(2026)
    qtbot.addWidget(dialog)
    assert dialog.rok() == "2026"
    dialog._rok.setText(" 2025 ")
    assert dialog.rok() == "2025"


def test_okno_skladki_za_zawieszony_miesiac_pokazuje_powod():
    from decimal import Decimal

    from eliczydlo.gui.screens.ryczalt import tekst_skladki
    from eliczydlo.uslugi.ryczalt import SkladkaZdrowotnaRyczaltu

    skladka = SkladkaZdrowotnaRyczaltu(
        miesiac="2026-07",
        przychod_narastajaco=Decimal("80000"),
        przychod_do_progu=Decimal("80000"),
        podstawa=Decimal("8000"),
        stopa=Decimal("0.09"),
        skladka=Decimal("0"),
        powod="działalność zawieszona cały miesiąc",
    )
    tekst = tekst_skladki(skladka)
    assert "0,00 zł" in tekst
    assert "działalność zawieszona cały miesiąc" in tekst


def test_wydruk_pit28_pokazuje_kwote_z_ewidencji():
    from eliczydlo.uslugi.ryczalt import Pit28Ryczaltu, tekst_pit28

    wynik = Pit28Ryczaltu(
        rok=2026,
        skladki_spoleczne_roku=Decimal("0"),
        przychod_roku=Decimal("10000"),
        zaliczki_roku=Decimal("1170.10"),
        odliczenie_zdrowotnej_roku=Decimal("249.18"),
        przychod_wg_stawki={Decimal("12"): Decimal("10000")},
        przychod_pkt_4=Decimal("0"),
        zaliczki_miesieczne=(Decimal("1170.10"),) + (Decimal("0"),) * 11,
        wplacone_zaliczki_miesieczne=(Decimal("0"),) * 12,
    )
    tekst = tekst_pit28(wynik)
    assert "Przychód roku: 10000,00 zł" in tekst
    assert "1170,10 zł" in tekst


def test_tekst_kwartalnej_niesie_termin_i_tytul_ppe():
    from decimal import Decimal as D

    wynik = ZaliczkaKwartalnaRyczaltu(
        rok=2026,
        kwartal=1,
        miesiace=(),
        zaliczka=D("1020.00"),
        termin=date(2026, 4, 20),
        podstawa="rozpoczęcie działalności w 2026 r.",
        tytul_przelewu="PPE 1K/2026 NIP 1122003017",
    )
    tekst = ekran.tekst_kwartalnej(wynik)
    assert "1020,00" in tekst
    assert "2026-04-20" in tekst
    assert "PPE" in tekst


def test_dialog_kwartalnej_zwraca_kwartal_i_kurs_jako_tekst(qtbot):
    dialog = ekran._KwartalnaDialog(2027)
    qtbot.addWidget(dialog)
    assert dialog.rok() == "2027"
    assert dialog.kwartal() == 1
    dialog._kwartal.setCurrentIndex(2)
    dialog._kurs.setText(" 4,3770 ")
    assert dialog.kwartal() == 3
    assert dialog.kurs_euro() == "4,3770"


def test_profil_dialog_ma_wplaty_ryczaltu_domyslnie_miesieczne(qtbot):
    from eliczydlo.gui.screens import profile_podatkowe as ekran_profili

    dialog = ekran_profili._ProfilDialog("Dodaj profil podatkowy", None, ())
    qtbot.addWidget(dialog)
    assert dialog.wplaty_ryczaltu() == "miesieczna"


def test_data_uzyskania_nie_jest_podstawiana_dzisiejsza(qtbot):
    """C122#5: pole daty startuje puste, a wpisana data wraca jako `date`. Pusta albo zła data to `None`."""
    dialog = ekran._PrzychodDialog()
    qtbot.addWidget(dialog)
    assert dialog.data() is None
    dialog._data.setText("2026-03-02")
    assert dialog.data() == date(2026, 3, 2)
    dialog._data.setText("2026-02-30")
    assert dialog.data() is None
