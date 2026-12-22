"""Kreator faktury: data sprzedaży do wysyłki przy usłudze okresowej.

Pole daty startuje z dzisiejszą datą jako podpowiedzią. Usługa okresowa nie może wziąć jej za
decyzję właściciela, więc dopóki właściciel sam nie ruszy pola, okno oddaje `None`, a formularz
(ta sama reguła co CLI) odmawia przed numerem. Zwykła faktura dalej bierze datę z pola.
Test woła prawdziwą metodę na atrapie okna.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog


class _Pole:
    def __init__(self, zaznaczone: bool) -> None:
        self._zaznaczone = zaznaczone

    def isChecked(self) -> bool:
        return self._zaznaczone


class _Okno:
    _data_sprzedazy_zlecenia = KreatorFakturyDialog._data_sprzedazy_zlecenia

    def __init__(self, okresowa: bool, ustawiona: bool) -> None:
        self._checkbox_okresowa = _Pole(okresowa)
        self._data_sprzedazy_ustawiona = ustawiona
        # Pole daty nie jest czytane, gdy odpowiedź to brak; atrapa go nie niesie.
        self._data_sprzedazy = None


def test_usluga_okresowa_bez_ustawionej_daty_to_brak_a_nie_dzis() -> None:
    assert _Okno(okresowa=True, ustawiona=False)._data_sprzedazy_zlecenia() is None
