"""Status stawki za rok w oknie pracującym na kopii z serwera.

Zapis statusu idzie łączem do serwera, a łącze przepuszcza tylko adaptery z listy `klienci.zdalne`
i oddaje wyniki tylko typów z rejestru kodeka. Gdyby `StatusRoku` nie był w rejestrze, serwer zapisałby
wiersz, a okno dostałoby odmowę, choć zapis się udał. Test sprawdza skutek na serwerze.

Serwerem jest baza testu za udawanym łączem (`tests/udawane_lacze_zdalne.py`).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens import estonski as estonski_modul
from eliczydlo.gui.screens.estonski import EkranEstonski
from tests.test_gui_estonski import _przygotuj
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy


def _uruchom_zdalny(qtbot, pomost_zadan, spolka) -> WatekZdalnyTestowy:
    cfg = core_config.wczytaj(sciezka_config=spolka.plik_config)
    watek = WatekZdalnyTestowy(cfg, spolka.sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    return watek


def test_status_roku_z_okna_zdalnego_zapisuje_stawke_na_serwerze(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Wynik zapisu statusu (`StatusRoku`) wraca łączem: okno nie pokazuje odmowy, a na serwerze stoi
    status za wybrany rok obok wcześniejszych."""
    spolka = dwa_podmioty_jdg_i_spolka.spolka
    _przygotuj(spolka, zawiadomienie=True)
    watek = _uruchom_zdalny(qtbot, pomost_zadan, spolka)
    try:
        ekran = EkranEstonski(watek.cfg_okna, watek)
        qtbot.addWidget(ekran)
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN):
            ekran._rok.setValue(2028)
            ekran.odswiez_stan()
        ekran._status_roku.setCurrentIndex(ekran._status_roku.findData("pozostaly"))
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STATUS, timeout=20000):
            ekran._przycisk_status.click()

        conn = db.polacz(spolka.sciezka_bazy)
        try:
            statusy = conn.execute("SELECT rok, status_stawki FROM estonski_status_roku ORDER BY rok").fetchall()
        finally:
            conn.close()
        assert [tuple(s) for s in statusy] == [(2026, "maly"), (2027, "maly"), (2028, "pozostaly")]
    finally:
        watek.zatrzymaj()
        watek.wait(30000)
