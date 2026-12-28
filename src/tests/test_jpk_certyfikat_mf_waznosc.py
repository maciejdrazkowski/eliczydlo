"""Ważność certyfikatu MF do szyfrowania klucza AES przed wysyłką JPK. `mf-prod.pem` ma
notAfter 7.07.2027 10:34 UTC, czyli ostatni dzień ważności to 7.07.2027. Od 8.07.2027
program odmawia, zanim cokolwiek trafi na bramkę."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.jpk import szyfrowanie
from eliczydlo.uslugi import skrzynka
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


def test_odmowa_po_wygasnieciu_mowi_o_aktualizacji_programu_a_nie_o_podmianie_pliku():
    with pytest.raises(VatJpkError) as blad:
        szyfrowanie.certyfikat_mf("prod", dzisiaj=date(2027, 7, 8))
    assert blad.value.kod == "jpk.szyfrowanie.certyfikat_wygasl"
    assert "zaktualizuj program" in str(blad.value)
    assert "podmień" not in str(blad.value)
