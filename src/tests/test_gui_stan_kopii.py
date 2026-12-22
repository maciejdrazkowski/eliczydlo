"""Pigułka wieku kopii, pasek „Odśwież kopię” i opisy wpisów zdalnych w historii."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import UTC, datetime, timedelta

from eliczydlo.gui.stan_kopii import StanKopii, napis_pigulki, opis_wieku, opis_zrodla

TERAZ = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)


def test_opis_wieku_idzie_od_chwili_przez_minuty_i_godziny_do_dni():
    assert opis_wieku(TERAZ, TERAZ) == "przed chwilą"
    assert opis_wieku(TERAZ - timedelta(minutes=5), TERAZ) == "5 min temu"
    assert opis_wieku(TERAZ - timedelta(hours=3), TERAZ) == "3 godz. temu"
    assert opis_wieku(TERAZ - timedelta(days=4), TERAZ) == "4 dni temu"


def test_pigulka_swieza_nie_prosi_o_odswiezenie():
    rodzaj, napis = napis_pigulki(StanKopii(pobrano=TERAZ - timedelta(minutes=2)), TERAZ, UTC)
    assert rodzaj == "swieza" and napis == "Kopia z 11:58 (2 min temu)"


@pytest.mark.parametrize(
    ("stan", "rodzaj", "fragment"),
    [
        (StanKopii(pobrano=TERAZ, bez_polaczenia=True), "uwaga", "Bez połączenia, tylko do odczytu"),
        (StanKopii(pobrano=TERAZ, nieaktualna=True), "uwaga", "odśwież"),
        (StanKopii(pobrano=TERAZ, odswiezanie=True), "odswiezanie", "Odświeżanie"),
        (StanKopii(pobrano=None), "uwaga", "Brak kopii"),
    ],
)
def test_pigulka_uwaga_i_odswiezanie_mowia_co_sie_dzieje(stan, rodzaj, fragment):
    wynik_rodzaj, napis = napis_pigulki(stan, TERAZ, UTC)
    assert wynik_rodzaj == rodzaj and fragment in napis


@pytest.mark.parametrize(
    ("stan", "opis"),
    [
        (StanKopii(pobrano=TERAZ - timedelta(minutes=2)), "kopia ksiąg z serwera z 11:58"),
        (
            StanKopii(pobrano=TERAZ - timedelta(minutes=2), bez_polaczenia=True),
            "kopia ksiąg z serwera z 11:58, bez połączenia, tylko do odczytu",
        ),
        (
            StanKopii(pobrano=TERAZ - timedelta(minutes=2), nieaktualna=True),
            "kopia ksiąg z serwera z 11:58, mogła się zestarzeć",
        ),
        (StanKopii(pobrano=TERAZ - timedelta(days=2)), "kopia ksiąg z serwera z 08.03 12:00"),
        (StanKopii(pobrano=TERAZ, odswiezanie=True), "kopia ksiąg z serwera, właśnie odświeżana"),
    ],
)
def test_opis_zrodla_mowi_o_kopii_z_serwera_i_jej_godzinie(stan, opis):
    assert opis_zrodla(stan, TERAZ, UTC) == opis


def test_pasek_kopii_pokazuje_stan_i_zglasza_klik_odswiez(qtbot):
    from eliczydlo.gui.powloka import PasekKopii

    pasek = PasekKopii()
    qtbot.addWidget(pasek)
    pasek.ustaw_stan(StanKopii(pobrano=datetime.now(UTC) - timedelta(minutes=7), bez_polaczenia=True))
    assert "Bez połączenia" in pasek.tekst() and "7 min temu" in pasek.tekst()
    with qtbot.waitSignal(pasek.odswiez_zadano, timeout=1000):
        pasek.przycisk_odswiez.click()


def test_historia_opisuje_wpisy_zdalne_po_ludzku_a_inne_zostawia():
    from eliczydlo.gui.screens.historia import opis_operacji

    assert "przyjęte" in opis_operacji("zdalne.rezerwacja")
    assert opis_operacji("zdalne.zakonczenie") == "Zlecenie z okna: zakończone"
    assert opis_operacji("faktura.wystaw") == "faktura.wystaw"
