"""Certyfikat MF do szyfrowania JPK: skrzynka uprzedza z wyprzedzeniem, a odmowa po wygaśnięciu każe zaktualizować program.

Certyfikat produkcyjny w pakiecie ma `notAfter` 7.07.2027, więc pozycja skrzynki zaczyna się 60 dni wcześniej,
czyli 8.05.2027, a pierwszy dzień po wygaśnięciu (8.07.2027) odmawia wysyłki."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.jpk import szyfrowanie
from eliczydlo.uslugi import skrzynka


def test_certyfikat_mf_produkcyjny_wygasa_7_lipca_2027():
    assert szyfrowanie.data_wygasniecia_certyfikatu_mf("prod") == date(2027, 7, 7)


def test_skrzynka_nie_pokazuje_certyfikatu_mf_w_marcu_2027():
    assert skrzynka._pozycje_certyfikatu_mf(date(2027, 3, 1)) == ()


def test_skrzynka_pokazuje_certyfikat_mf_od_60_dni_przed_wygasnieciem():
    assert skrzynka._pozycje_certyfikatu_mf(date(2027, 5, 7)) == ()

    pozycje = skrzynka._pozycje_certyfikatu_mf(date(2027, 5, 8))
    assert len(pozycje) == 1
    assert pozycje[0].identyfikator == "certyfikat-mf:prod"
    assert "aktualizuj program" in pozycje[0].naprawa


def test_ostatni_dzien_waznosci_certyfikatu_mf_jeszcze_wysyla():
    assert szyfrowanie.certyfikat_mf("prod", dzisiaj=date(2027, 7, 7))


def test_wysylka_po_wygasnieciu_odmawia_i_mowi_o_aktualizacji_programu():
    with pytest.raises(VatJpkError) as blad:
        szyfrowanie.certyfikat_mf("prod", dzisiaj=date(2027, 7, 8))
    assert blad.value.kod == "jpk.szyfrowanie.certyfikat_wygasl"
    assert "zaktualizuj program" in str(blad.value)
    assert "podmień" not in str(blad.value)
