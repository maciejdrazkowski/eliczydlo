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
    # 12:00 UTC w marcu 2027 to 13:00 czasu polskiego (CET): godzina ma być polska, nie z UTC ani z zegara systemu.
    rodzaj, napis = napis_pigulki(StanKopii(pobrano=TERAZ - timedelta(minutes=2)), TERAZ)
    assert rodzaj == "swieza" and napis == "Kopia z 12:58 (2 min temu)"


def test_pigulka_datuje_dzien_czasem_polskim_a_nie_utc():
    # 23:30 UTC to 00:30 w Polsce następnego dnia; teraz 23:45 UTC to 00:45 tego samego dnia. W UTC oba znaczniki
    # byłyby tego samego dnia i napis wyglądałby jak „23:30”.
    teraz = datetime(2027, 3, 10, 23, 45, tzinfo=UTC)
    rodzaj, napis = napis_pigulki(StanKopii(pobrano=datetime(2027, 3, 10, 23, 30, tzinfo=UTC)), teraz)
    assert rodzaj == "swieza" and napis == "Kopia z 00:30 (15 min temu)"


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
    wynik_rodzaj, napis = napis_pigulki(stan, TERAZ)
    assert wynik_rodzaj == rodzaj and fragment in napis


@pytest.mark.parametrize(
    ("stan", "opis"),
    [
        (StanKopii(pobrano=TERAZ - timedelta(minutes=2)), "kopia ksiąg z serwera z 12:58"),
        (
            StanKopii(pobrano=TERAZ - timedelta(minutes=2), bez_polaczenia=True),
            "kopia ksiąg z serwera z 12:58, bez połączenia, tylko do odczytu",
        ),
        (
            StanKopii(pobrano=TERAZ - timedelta(minutes=2), nieaktualna=True),
            "kopia ksiąg z serwera z 12:58, mogła się zestarzeć",
        ),
        (StanKopii(pobrano=TERAZ - timedelta(days=2)), "kopia ksiąg z serwera z 08.03 13:00"),
        (StanKopii(pobrano=TERAZ, odswiezanie=True), "kopia ksiąg z serwera, właśnie odświeżana"),
    ],
)
def test_opis_zrodla_mowi_o_kopii_z_serwera_i_jej_godzinie(stan, opis):
    assert opis_zrodla(stan, TERAZ) == opis


def test_pas_stanu_pokazuje_wiek_kopii_i_zglasza_klik_odswiez(qtbot):
    from PySide6.QtWidgets import QLabel

    from eliczydlo.gui.szkielet import PasStanu

    pas = PasStanu()
    qtbot.addWidget(pas)
    stan = StanKopii(pobrano=datetime.now(UTC) - timedelta(minutes=7), bez_polaczenia=True)
    _, tekst = napis_pigulki(stan, datetime.now(UTC))
    pas.ustaw(tekst, "uwaga")
    pas.pokaz_odswiez(True)
    etykieta = pas.findChild(QLabel, "pas_stanu_tekst")
    assert "Bez połączenia" in etykieta.text() and "7 min temu" in etykieta.text()
    assert not pas.isHidden()
    with qtbot.waitSignal(pas.odswiez_zadano, timeout=1000):
        pas.przycisk_odswiez.click()


def test_historia_opisuje_wpisy_zdalne_po_ludzku_a_inne_zostawia():
    from eliczydlo.uslugi.historia import opis_operacji

    assert "przyjęte" in opis_operacji("zdalne.rezerwacja")
    assert opis_operacji("zdalne.zakonczenie") == "Zlecenie z okna: zakończone"
    assert opis_operacji("faktura.wystaw") == "faktura.wystaw"


def test_klik_odswiez_wylacza_przycisk_do_chwili_wyniku(qtbot):
    """Klik gasi „Odśwież kopię”: kolejne kliki nie kolejkują pełnych pobrań."""
    from eliczydlo.gui.szkielet import PasStanu

    pas = PasStanu()
    qtbot.addWidget(pas)
    pas.pokaz_odswiez(True)
    stan = StanKopii(pobrano=datetime.now(UTC) - timedelta(minutes=7), bez_polaczenia=True)
    pas.ustaw_kopie(stan, "Bez połączenia")
    with qtbot.waitSignal(pas.odswiez_zadano, timeout=1000):
        pas.przycisk_odswiez.click()
    assert not pas.przycisk_odswiez.isEnabled()


def test_podpowiedz_pasa_niesie_przyczyne_kopii(qtbot):
    """Powód, dla którego kopia jest stara, jest w podpowiedzi pasa, a nie tylko w pigułce."""
    from eliczydlo.gui.szkielet import PasStanu

    pas = PasStanu()
    qtbot.addWidget(pas)
    stan = StanKopii(
        pobrano=datetime.now(UTC) - timedelta(minutes=7),
        bez_polaczenia=True,
        przyczyna="Nie udało się odświeżyć kopii: brak sieci.",
    )
    pas.ustaw_kopie(stan, "Bez połączenia")
    assert pas.przycisk_odswiez.toolTip() == "Nie udało się odświeżyć kopii: brak sieci."
