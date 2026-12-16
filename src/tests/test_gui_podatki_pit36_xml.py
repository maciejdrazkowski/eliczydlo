"""Dialog danych zeznania PIT-36 na ekranie Podatki.

Pola dialogu idą do `polecenia.zapisz_dane_pit36` jako napisy pod nazwami
parametrów usługi. Test pilnuje, że dialog nie gubi i nie dokłada żadnego pola
względem adaptera, i że napis z pola wraca bez spacji na brzegach."""

from __future__ import annotations

import inspect

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_pit36_xml import DialogDanePit36


def test_dialog_oddaje_pola_pod_nazwami_parametrow_uslugi(qtbot):
    dialog = DialogDanePit36(2026)
    qtbot.addWidget(dialog)
    dialog._pola["wojewodztwo"].setText("  mazowieckie ")

    parametry = set(inspect.signature(polecenia.zapisz_dane_pit36).parameters) - {"cfg", "conn", "rok", "kontekst"}
    wartosci = dialog.wartosci()

    assert set(wartosci) == parametry
    assert wartosci["wojewodztwo"] == "mazowieckie"
    assert wartosci["ulica"] == ""
