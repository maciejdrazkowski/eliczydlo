"""Okno zapłaty faktury VAT RR: faktura idzie z zaznaczenia w tabeli, a tytuł przelewu z numerem i datą faktury
jest podpowiedzią, którą użytkownik może poprawić (art. 116 ust. 6 pkt 3 ustawy o VAT)."""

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


def test_zaplata_rr_przekazuje_id_z_zaznaczenia_i_podpowiada_tytul(qtbot):
    okno = ZaplataRRDialog(_faktura("Zapłata faktury VAT RR/2027/0001 z 15.04.2027"))
    qtbot.addWidget(okno)

    assert okno.parametry()["faktura_rr_id"] == 7
    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027"

    okno._tytul.setText("Zapłata faktury VAT RR/2027/0001 z 15.04.2027 nr 3")

    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027 nr 3"


def test_zaplata_rr_bez_podpowiedzi_zostawia_tytul_pusty(qtbot):
    okno = ZaplataRRDialog(_faktura(None))
    qtbot.addWidget(okno)

    assert okno.parametry()["tytul_przelewu"] is None
