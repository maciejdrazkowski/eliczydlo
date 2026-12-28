"""Ważność certyfikatu MF do szyfrowania klucza AES przed wysyłką JPK. `mf-prod.pem` ma
notAfter 7.07.2027 10:34 UTC, czyli ostatni dzień ważności to 7.07.2027. Od 8.07.2027
program odmawia, zanim cokolwiek trafi na bramkę."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import VatJpkError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import szyfrowanie
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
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


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _konfiguracja(tmp_path, forma_prawna: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        },
    )


def _pozycje_certyfikatu_mf(cfg: Konfiguracja, conn, dzisiaj: date) -> list:
    """Pozycje certyfikatu MF tak, jak widzi je użytkownik: przez `skrzynka_pracy`, nie przez prywatną funkcję."""
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj, certyfikat_sprawdzony=False)
    return [p for p in wynik.pozycje if p.identyfikator == "certyfikat-mf:prod"]


def test_skrzynka_nie_pokazuje_certyfikatu_mf_w_marcu_2027(tmp_path, conn):
    assert _pozycje_certyfikatu_mf(_konfiguracja(tmp_path, "jdg"), conn, date(2027, 3, 1)) == []


def test_skrzynka_pokazuje_certyfikat_mf_od_60_dni_przed_wygasnieciem_dla_jdg(tmp_path, conn):
    cfg = _konfiguracja(tmp_path, "jdg")
    assert _pozycje_certyfikatu_mf(cfg, conn, date(2027, 5, 7)) == []

    (pozycja,) = _pozycje_certyfikatu_mf(cfg, conn, date(2027, 5, 8))
    assert pozycja.kategoria == "Terminy"
    assert "Zaktualizuj program" in pozycja.naprawa


def test_spolka_nie_dostaje_ostrzezenia_o_certyfikacie_mf_bo_program_jej_nie_wysyla(tmp_path, conn):
    """Spółka wysyła JPK plikiem podpisanym zewnętrznie, więc program nie wysyła go bramką MF i ostrzeżenie o tym
    certyfikacie by jej nie dotyczyło."""
    assert _pozycje_certyfikatu_mf(_konfiguracja(tmp_path, "sp_zoo"), conn, date(2027, 5, 10)) == []


def test_po_wygasnieciu_pozycja_mowi_o_wygasnieciu_i_nie_radzi_czekac(tmp_path, conn):
    """Po 7.07.2027 pozycja nie może dalej mówić „wygasa” ani „zanim wygaśnie”: certyfikat już wygasł."""
    (pozycja,) = _pozycje_certyfikatu_mf(_konfiguracja(tmp_path, "jdg"), conn, date(2027, 7, 8))
    assert "wygasł 2027-07-07" in pozycja.zdanie
    assert "wygasa " not in pozycja.zdanie
    assert "zanim" not in pozycja.naprawa
    assert "Zaktualizuj program" in pozycja.naprawa


def test_odmowa_po_wygasnieciu_mowi_o_aktualizacji_programu_a_nie_o_podmianie_pliku():
    with pytest.raises(VatJpkError) as blad:
        szyfrowanie.certyfikat_mf("prod", dzisiaj=date(2027, 7, 8))
    assert blad.value.kod == "jpk.szyfrowanie.certyfikat_wygasl"
    assert "zaktualizuj program" in str(blad.value)
    assert "podmień" not in str(blad.value)
