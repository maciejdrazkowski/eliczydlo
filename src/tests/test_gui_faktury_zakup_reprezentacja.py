"""Ekran Faktury zakupu: „Oznacz reprezentację” działa tylko przed zaksięgowaniem.

Okno woła tę samą funkcję co `kpir reprezentacja` i strona (reguła 4): podstawiamy
`uslugi.kpir.oznacz_zakup_jako_reprezentacje` i sprawdzamy, że przycisk ją wywołuje
z właściwą fakturą i flagą. Po zaksięgowaniu przyciski są wyłączone.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.bledy import NieprawidloweDaneError  # noqa: E402
from eliczydlo.gui.screens import faktury_zakup as ekran_modul  # noqa: E402
from eliczydlo.uslugi import kpir as uslugi_kpir  # noqa: E402
from tests.test_gui_faktury_zakup_pominiecie import (  # noqa: E402
    _cfg,
    _ekran,
    _wstaw_fakture_zakupu,
    _zaznacz_pierwszy,
    watek_gotowy,  # noqa: F401 (fixtura)
)


def test_przyciski_reprezentacji_aktywne_dla_niezaksiegowanej(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    assert ekran._przycisk_reprezentacja.isEnabled() is True
    assert ekran._przycisk_cofnij_reprezentacje.isEnabled() is True


@pytest.mark.parametrize(
    ("przycisk", "oczekiwana_flaga"),
    [("_przycisk_reprezentacja", True), ("_przycisk_cofnij_reprezentacje", False)],
)
def test_oznacz_reprezentacje_wola_usluge_z_faktura_i_flaga(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, przycisk, oczekiwana_flaga
):
    """R057#3: „Cofnij reprezentację” wola tę samą usługę z flagą False, a nie True. Bez tego testu zmiana lambdy
    na `_zmien_reprezentacje(True)` przechodziła przez testy."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    wolania: list[tuple[int, bool]] = []

    def _przechwyc(cfg_, conn_, *, kontekst, faktura_zakupu_id, reprezentacja):
        wolania.append((faktura_zakupu_id, reprezentacja))

    monkeypatch.setattr(uslugi_kpir, "oznacz_zakup_jako_reprezentacje", _przechwyc)

    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_REPREZENTACJA,
        ekran_modul._POL_LISTA,
        timeout=5000,
    ):
        getattr(ekran, przycisk).click()

    assert wolania == [(1, oczekiwana_flaga)]


def test_po_zaksiegowaniu_przyciski_reprezentacji_wylaczone(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    watek.conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'zaksiegowana' WHERE id = 1")
    watek.conn.commit()
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    assert ekran._przycisk_reprezentacja.isEnabled() is False
    assert ekran._przycisk_cofnij_reprezentacje.isEnabled() is False


def test_odmowa_reprezentacji_zdejmuje_zaslone_i_odblokowuje_przyciski(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Usługa odmawia reprezentacji: okno pokazuje błąd, zasłona schodzi, a oba przyciski wracają."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    def _odmowa(*_args, **_kwargs):
        raise NieprawidloweDaneError("Reprezentacja nie jest obsługiwana przy tej fakturze.", kod="test.reprezentacja")

    monkeypatch.setattr(uslugi_kpir, "oznacz_zakup_jako_reprezentacje", _odmowa)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_reprezentacja.click()

    assert len(zapadka_okien_bledu) == 1
    assert ekran._zajety is False
    assert ekran._zaslona.isHidden()
    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_reprezentacja.isEnabled() is True
    assert ekran._przycisk_cofnij_reprezentacje.isEnabled() is True
