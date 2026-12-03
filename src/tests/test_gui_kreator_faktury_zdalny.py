"""Kreator faktury w oknie zdalnym: serwer dostaje napisy formularza (walidacja
zostaje po stronie usługi), a wynik nierozstrzygnięty ma osobny stan z pytaniem
o stan polecenia, bez automatycznego ponowienia.

Serwerem jest udawane łącze testów (`tests/udawane_lacze_zdalne.py`), KSeF to
`httpx.MockTransport` z `test_gui_faktury_sprzedaz.py`.
"""

from __future__ import annotations

import json
import sqlite3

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
    komunikaty: list[str] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2])
    )
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client)
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    dialog.komunikaty_testu = komunikaty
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


def _numer_faktury_na_serwerze(watek) -> str:
    conn = sqlite3.connect(watek.lacze.sciezka_bazy)
    try:
        return conn.execute("SELECT numer FROM faktura_sprzedazy").fetchone()[0]
    finally:
        conn.close()


def _nr_ksef_z_dziennika_serwera(watek) -> str:
    conn = sqlite3.connect(watek.lacze.sciezka_bazy)
    try:
        dane = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_wyslana_ksef'"
        ).fetchone()[0]
    finally:
        conn.close()
    return json.loads(dane)["nr_ksef"]


def _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan) -> str:
    watek.lacze.nierozstrzygnij = "wykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    return dialog._nierozstrzygniete.command_id


def test_sprawdzenie_stanu_gdy_serwer_wykonal_polecenie_pokazuje_numer_i_zamyka_kreator(
    qtbot, kreator, pomost_zadan
):
    dialog, watek = kreator
    command_id = _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted, timeout=5000)

    assert watek.lacze.zapytania_o_stan == [command_id]
    numer = _numer_faktury_na_serwerze(watek)
    assert len(dialog.komunikaty_testu) == 1
    assert f"Wystawiono fakturę {numer}" in dialog.komunikaty_testu[0]
    nr_ksef = _nr_ksef_z_dziennika_serwera(watek)
    assert nr_ksef and f"Numer KSeF: {nr_ksef}" in dialog.komunikaty_testu[0]
    assert len(_zapisy_faktury(watek)) == 1, "numer z dziennika, bez ponowienia zapisu"


def test_zakonczone_bez_wpisu_o_wystawieniu_zostawia_zdanie_bez_numeru(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    watek.lacze.stan = lambda podmiot, command_id: {"stan": "zakonczone", "wpisy": []}

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert "ZOSTAŁA wystawiona" in dialog._etykieta_siec.text()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog.komunikaty_testu == []


def test_wpis_o_wystawieniu_bez_odczytu_numeru_zostawia_zdanie_bez_numeru(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    wpis = {"id": 999999, "ts": "2026-03-01T10:00:00.000Z", "operacja": "faktura_wyslana_ksef",
            "encja": "faktura_sprzedazy", "encja_id": None, "source": "gui", "reason": "test"}
    watek.lacze.stan = lambda podmiot, command_id: {"stan": "zakonczone", "wpisy": [wpis]}

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert "ZOSTAŁA wystawiona" in dialog._etykieta_siec.text()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.komunikaty_testu == []


def test_zakonczone_z_odrzuceniem_przez_ksef_nie_twierdzi_ze_faktura_powstala(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    wpis = {"id": 1, "ts": "2026-03-01T10:00:00.000Z", "operacja": "faktura_odrzucona_ksef",
            "encja": "faktura_sprzedazy", "encja_id": None, "source": "gui", "reason": "test"}
    watek.lacze.stan = lambda podmiot, command_id: {"stan": "zakonczone", "wpisy": [wpis]}

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert "ODRZUCIŁ" in dialog._etykieta_siec.text()
    assert "ZOSTAŁA wystawiona" not in dialog._etykieta_siec.text()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog.komunikaty_testu == []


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
