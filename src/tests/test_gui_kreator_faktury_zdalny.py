"""Kreator faktury w oknie zdalnym: serwer dostaje napisy formularza (walidacja
zostaje po stronie usługi), a wynik nierozstrzygnięty ma osobny stan z pytaniem
o stan polecenia, bez automatycznego ponowienia.

Serwerem jest udawane łącze testów (`tests/udawane_lacze_zdalne.py`), KSeF to
`httpx.MockTransport` z `test_gui_faktury_sprzedaz.py`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from tests.test_gui_faktury_sprzedaz import (  # noqa: F401 — fikstury
    _wypelnij_kreator,
    mock_ksef_client,
    watek_gotowy,
)


@pytest.fixture
def kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client):
    cfg, watek = watek_gotowy
    if not watek.tryb_zdalny:
        pytest.skip("test dotyczy okna zdalnego (ELICZYDLO_TEST_WATEK=zdalny)")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client)
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    return dialog, watek


def _zapisy_faktury(watek):
    return [w for w in watek.lacze.wywolania if w[1] == "wystaw_fakture_z_formularza"]


def test_serwer_dostaje_napisy_formularza_w_potwierdzonym_zapisie(qtbot, kreator):
    dialog, watek = kreator

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()

    (_podmiot, _nazwa, argumenty, nazwane, potwierdzenie), = _zapisy_faktury(watek)
    assert potwierdzenie is True
    assert argumenty == ()
    assert "http" not in nazwane, "klient HTTP okna nie idzie przez łącze"
    assert nazwane["nabywca_nip"] == "1111111111"
    pola = nazwane["pola"]
    assert pola["nabywca_nazwa"] == "Gmina Testowa" and pola["miejsce_wystawienia"] == "Warszawa"
    assert all(isinstance(wartosc, (str, bool)) for wartosc in pola.values())
    assert [p["nazwa"] for p in nazwane["pozycje"]] == ["Usługa programistyczna"]
    assert nazwane["pozycje"][0]["cena_netto"] == "1000,00"
    assert all(isinstance(wartosc, (str, bool, type(None))) for p in nazwane["pozycje"] for wartosc in p.values())


def test_pozycja_odrzucona_przez_kontrole_okna_nie_wychodzi_do_serwera(
    qtbot, kreator, zapadka_okien_bledu
):
    dialog, watek = kreator
    dialog._tabela_pozycji.item(0, 3).setText("nie-liczba")

    # Kontrola okna przed dialogiem potwierdzenia: zlecenie nie wychodzi.
    dialog._przycisk_wystaw.click()

    assert _zapisy_faktury(watek) == []


def test_wynik_nierozstrzygniety_blokuje_wystawienie_i_nie_ponawia_sam(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "wykonane"

    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()

    assert "NIE WIADOMO" in dialog._etykieta_siec.text()
    assert "drugi raz" in dialog._etykieta_siec.text()
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog._przycisk_sprawdz_stan.isHidden() is False
    qtbot.wait(300)
    assert len(_zapisy_faktury(watek)) == 1, "bez automatycznego ponowienia"
    assert watek.lacze.zapytania_o_stan == [], "o stan pyta dopiero kliknięcie"


def test_sprawdzenie_stanu_gdy_serwer_wykonal_polecenie_nie_odblokowuje_wystawienia(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "wykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    command_id = dialog._nierozstrzygniete.command_id

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert watek.lacze.zapytania_o_stan == [command_id]
    assert "ZOSTAŁA wystawiona" in dialog._etykieta_siec.text()
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert len(_zapisy_faktury(watek)) == 1


def test_sprawdzenie_stanu_gdy_serwer_nie_ma_sladu_polecenia_odblokowuje_wystawienie(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    assert dialog._przycisk_wystaw.isEnabled() is False

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: dialog._przycisk_wystaw.isEnabled(), timeout=5000)

    assert "NIE została wystawiona" in dialog._etykieta_siec.text()
    assert dialog._przycisk_sprawdz_stan.isHidden() is True
    assert len(_zapisy_faktury(watek)) == 1, "ponowienie dopiero z decyzji użytkownika"

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()
    assert len(_zapisy_faktury(watek)) == 2


def test_serwer_w_trakcie_wykonywania_zostawia_blokade(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    watek.lacze.stan_wymuszony = "w_toku"

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert "nadal wykonuje" in dialog._etykieta_siec.text()
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog._przycisk_sprawdz_stan.isHidden() is False
