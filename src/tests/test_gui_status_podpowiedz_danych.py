"""Podpowiedź statusu niesie datę danych Pulpitu w spoczynku.

Komunikat („gotowe”, „pracuje”, błąd) ma w podpowiedzi własną treść. Po jego wygaśnięciu wraca data
danych. Przed poprawką `EtykietaElidowana.setText` kasował datę przy każdym komunikacie, a po wygaśnięciu
podpowiedź zostawała pusta albo wracała do tekstu spoczynku.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.powloka import StatusSynchronizacji  # noqa: E402

DATA = "Dane z 28.12.2026, 13:20"


def test_w_spoczynku_podpowiedz_niesie_date_danych(qtbot):
    status = StatusSynchronizacji()
    qtbot.addWidget(status)

    status.ustaw_podpowiedz_spoczynku(DATA)
    status.bezczynny()

    assert status.toolTip() == DATA


def test_komunikat_ma_wlasna_podpowiedz_a_po_wygasnieciu_wraca_data(qtbot):
    status = StatusSynchronizacji()
    qtbot.addWidget(status)
    status.ustaw_podpowiedz_spoczynku(DATA)

    status.gotowe("Pulpit zaktualizowany.", wygasnij_po_ms=50)
    assert status.toolTip() == "Pulpit zaktualizowany."

    qtbot.waitUntil(lambda: status.toolTip() == DATA, timeout=2000)


def test_data_ustawiona_w_trakcie_komunikatu_jest_widoczna_po_wygasnieciu(qtbot):
    status = StatusSynchronizacji()
    qtbot.addWidget(status)
    status.gotowe("Księga zaktualizowana.", wygasnij_po_ms=50)

    status.ustaw_podpowiedz_spoczynku(DATA)
    assert status.toolTip() == "Księga zaktualizowana."

    qtbot.waitUntil(lambda: status.toolTip() == DATA, timeout=2000)
