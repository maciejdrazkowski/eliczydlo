"""Okno zapłaty faktury VAT RR: faktura idzie z zaznaczenia w tabeli. Tytuł przelewu zostaje pusty, a numer i data
faktury są podpowiedzią do przepisania z wyciągu (art. 116 ust. 6 pkt 3 ustawy o VAT). Gotówka nie wysyła rachunku ani tytułu."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.dialogi_vat_rr import ZaplataRRDialog
from eliczydlo.uslugi.vat_rr import WierszRR


def _faktura(podpowiedz: str | None) -> WierszRR:
    return WierszRR(
        id=7,
        numer="RR/2027/0001",
        rolnik_nazwa="Jan Kowalski",
        data_nabycia="2027-04-15",
        data_wystawienia="2027-04-15",
        wartosc_netto="10000.00",
        kwota_zwrotu="700.00",
        wartosc_brutto="10700.00",
        data_zaplaty=None,
        forma_zaplaty=None,
        ma_prawo_odliczenia=None,
        powod_odliczenia=None,
        tytul_przelewu_podpowiedz=podpowiedz,
    )


def test_zaplata_rr_przekazuje_id_z_zaznaczenia_i_zostawia_tytul_pusty(qtbot):
    okno = ZaplataRRDialog(_faktura("Zapłata faktury VAT RR/2027/0001 z 15.04.2027"))
    qtbot.addWidget(okno)

    assert okno.parametry()["faktura_rr_id"] == 7
    # Tytuł zapisuje fakt zapłaty, więc program go nie wpisuje: numer i data są tylko podpowiedzią obok.
    assert okno._tytul.text() == ""
    assert okno.parametry()["tytul_przelewu"] is None
    assert "Zapłata faktury VAT RR/2027/0001 z 15.04.2027" in okno._podpowiedz.text()

    okno._tytul.setText("Zapłata faktury VAT RR/2027/0001 z 15.04.2027 nr 3")

    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027 nr 3"


def test_zaplata_rr_gotowka_nie_wysyla_rachunku_ani_tytulu(qtbot):
    okno = ZaplataRRDialog(_faktura("Zapłata faktury VAT RR/2027/0001 z 15.04.2027"))
    qtbot.addWidget(okno)
    okno._rachunek.setText("10203040506070809010111213")
    okno._tytul.setText("Zapłata faktury VAT RR/2027/0001 z 15.04.2027")

    okno._forma.setCurrentIndex(1)  # gotówka

    assert okno.parametry()["forma"] == "gotowka"
    assert okno.parametry()["rachunek"] is None
    assert okno.parametry()["tytul_przelewu"] is None
    assert not okno._tytul.isEnabled()
    assert not okno._rachunek.isEnabled()

    okno._forma.setCurrentIndex(0)  # przelew

    assert okno._tytul.isEnabled()
    assert okno.parametry()["rachunek"] == "10203040506070809010111213"
    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027"


def test_zaplata_rr_bez_podpowiedzi_zostawia_tytul_pusty(qtbot):
    okno = ZaplataRRDialog(_faktura(None))
    qtbot.addWidget(okno)

    assert okno.parametry()["tytul_przelewu"] is None
