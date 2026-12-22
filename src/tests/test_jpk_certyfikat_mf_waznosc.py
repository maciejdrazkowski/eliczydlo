"""Ważność certyfikatu MF do szyfrowania klucza AES przed wysyłką JPK. `mf-prod.pem` ma
notAfter 7.07.2027 10:34 UTC, czyli ostatni dzień ważności to 7.07.2027. Od 8.07.2027
program odmawia, zanim cokolwiek trafi na bramkę."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.jpk import szyfrowanie
from tests.test_jpk_bramka import _atrapa_zakaz_ruchu, _wyslij


def test_certyfikat_mf_prod_w_ostatnim_dniu_waznosci_jest_dobry():
    assert szyfrowanie.certyfikat_mf("prod", dzisiaj=date(2027, 7, 7))


def test_certyfikat_mf_prod_po_koncu_waznosci_to_odmowa():
    with pytest.raises(VatJpkError, match="wygasł 2027-07-07"):
        szyfrowanie.certyfikat_mf("prod", dzisiaj=date(2027, 7, 8))


def test_szyfrowanie_paczki_po_wygasnieciu_certyfikatu_odmawia():
    with pytest.raises(VatJpkError, match="wygasł 2027-07-07"):
        szyfrowanie.szyfruj_paczke(
            b"<JPK/>", "prod", "JPK_VAT_2027_07.xml", dzisiaj=date(2027, 7, 8)
        )


def test_wyslij_bez_daty_po_wygasnieciu_certyfikatu_odmawia_przed_sesja(tmp_path, monkeypatch):
    """Zwykła ścieżka bramki nie podaje `dzisiaj`: data bierze się z zegara programu. Zegar ustawiony
    na 8.07.2027 (po ostatnim dniu ważności) ma odmówić przed `InitUpload`, bez żadnego żądania."""
    monkeypatch.setattr(szyfrowanie, "dzien_w_polsce", lambda _iso: date(2027, 7, 8))
    atrapa = _atrapa_zakaz_ruchu()

    with pytest.raises(VatJpkError, match="wygasł 2027-07-07"):
        _wyslij(tmp_path, atrapa)

    assert atrapa.wywolania == []
