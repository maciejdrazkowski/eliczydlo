"""Okno Środki trwałe: dialog „Stawka na rok” zbiera rok, stawkę i przypadek podwyższenia dla
`polecenia.zmien_stawke_roku` (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT). Dialog nie liczy
i nie zna terminu; odmowy zwraca usługa.

`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import parsuj_procent
from eliczydlo.gui.dialogi_srodki_trwale import ZmienStawkeDialog
from eliczydlo.kpir.srodki_trwale import WierszSrodkaTrwalego


def _wiersz() -> WierszSrodkaTrwalego:
    return WierszSrodkaTrwalego(
        id=1,
        nazwa="Maszyna",
        kst="803",
        data_przyjecia="2026-01-15",
        wartosc_poczatkowa=Decimal("100000.00"),
        metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.14"),
        odpis_miesieczny=Decimal("1166.67"),
        dotychczasowe_odpisy=Decimal("0"),
        wartosc_netto=Decimal("100000.00"),
    )


def test_dialog_zwraca_rok_stawke_i_przypadek(qtbot):
    dialog = ZmienStawkeDialog(_wiersz())
    qtbot.addWidget(dialog)
    dialog._pole_rok.setText("2027")
    dialog._pole_stawka.setText("20")
    dialog._przypadek.setCurrentIndex(dialog._przypadek.findData("szybki_postep"))

    assert dialog.rok() == 2027
    assert parsuj_procent(dialog.stawka()) == Decimal("0.20")
    assert dialog.podstawa() == "szybki_postep"


def test_dialog_obnizenie_nie_ma_przypadku(qtbot):
    dialog = ZmienStawkeDialog(_wiersz())
    qtbot.addWidget(dialog)
    dialog._pole_rok.setText("2027")
    dialog._pole_stawka.setText("10")

    assert dialog.podstawa() is None
    assert parsuj_procent(dialog.stawka()) == Decimal("0.10")


def test_dialog_odrzuca_rok_inny_niz_cztery_cyfry(qtbot):
    dialog = ZmienStawkeDialog(_wiersz())
    qtbot.addWidget(dialog)
    dialog._pole_rok.setText("27")

    with pytest.raises(NieprawidloweDaneError):
        dialog.rok()
