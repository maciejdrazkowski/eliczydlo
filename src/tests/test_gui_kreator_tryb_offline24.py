"""Kreator faktury w oknie: wybór trybu wystawienia online albo offline24 (art. 106nda ust. 1-2 ustawy o VAT)
dochodzi do wystawienia jako ten sam tryb, który użytkownik wybrał w kreatorze.

Test buduje prawdziwy KreatorFakturyDialog na wątku testu i klika „Wystaw fakturę”. Lokalnie adapter
`polecenia.wystaw_fakture` dostaje `tryb` z argumentów zlecenia (atrapa przerywa przed KSeF); w oknie
zdalnym łącze testów zapisuje argumenty `wystaw_fakture_z_formularza`, a tryb offline nie wychodzi do KSeF
przy wystawieniu, więc test nie łączy się z siecią.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import FakturyError
from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui import polecenia
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from tests.test_gui_faktury_sprzedaz import (  # noqa: F401 — fikstury
    _wypelnij_kreator,
    mock_ksef_client,
    watek_gotowy,
)


def _kreator(qtbot, pomost_zadan, cfg, watek, klient_http) -> KreatorFakturyDialog:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient_http)
        qtbot.addWidget(dialog)
    return dialog


def test_domyslny_tryb_wystawienia_to_online(qtbot, watek_gotowy, pomost_zadan, mock_ksef_client):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek, mock_ksef_client)

    assert dialog._combo_tryb_wystawienia.currentData() == "online"
    assert dialog._tryb_wystawienia() == "online"


@pytest.mark.parametrize("wybor", ["online", "offline"])
def test_wystaw_przekazuje_wybrany_tryb_do_adaptera(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch, wybor
):
    cfg, watek = watek_gotowy
    dialog = _kreator(qtbot, pomost_zadan, cfg, watek, mock_ksef_client)
    _wypelnij_kreator(dialog)
    dialog._combo_tryb_wystawienia.setCurrentIndex(dialog._combo_tryb_wystawienia.findData(wybor))
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    trybu_adaptera: list[str] = []

    def atrapa(cfg_adaptera, conn, zbuduj_dane, **kwargs):
        trybu_adaptera.append(kwargs["tryb"])
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_fakture", atrapa)

    # Atrapa rzuca FakturyError, więc polecenie kończy się sygnałem `blad` (nie `wynik_gotowy`).
    with qtbot.waitSignal(
        pomost_zadan.blad,
        timeout=15000,
        check_params_cb=lambda id_p, _w: id_p == kreator_modul._POL_WYSTAW,
    ):
        dialog._przycisk_wystaw.click()
        # Odczyt rachunku wraca bez ostrzeżenia, więc pytanie się zgadza i zapis rusza.
        dialog._wynik_gotowy(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, SimpleNamespace(ostrzezenie_rachunku=None))

    if watek.tryb_zdalny:
        trybu_adaptera = [
            w[3]["tryb"] for w in watek.lacze.wywolania if w[1] == "wystaw_fakture_z_formularza"
        ]
    assert trybu_adaptera == [wybor]
