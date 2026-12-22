"""Testy ładowania config.toml (core.config)."""

from __future__ import annotations

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config
from tests.conftest import REPO_ROOT


def test_znajdz_katalog_glowny_znajduje_repo_root():
    root = config.znajdz_katalog_glowny(REPO_ROOT / "src" / "eliczydlo" / "core")
    assert root == REPO_ROOT


def test_wczytaj_config():
    cfg = config.wczytaj(REPO_ROOT)
    assert cfg.firma_nip == "1122003017"
    assert cfg.sciezka("baza_danych") == REPO_ROOT / "dane" / "eliczydlo.db"
    assert cfg.ksef_srodowisko_domyslne == "test"
    assert cfg.ksef_base_url("test") == "https://api-test.ksef.mf.gov.pl/api/v2"


def test_przykladowy_config_zostawia_dane_podatnika_i_urzedu_puste():
    # Przykładowy config nie nosi danych podatnika ani urzędu: każde takie pole odmawia, dopóki puste.
    cfg = config.wczytaj(REPO_ROOT)
    with pytest.raises(KonfiguracjaError, match="data_urodzenia"):
        cfg.podatnik_data_urodzenia
    with pytest.raises(KonfiguracjaError, match="email"):
        cfg.podatnik_email
    with pytest.raises(KonfiguracjaError, match="adres_zamieszkania"):
        cfg.podatnik_adres_zamieszkania
    with pytest.raises(KonfiguracjaError, match="adres"):
        cfg.firma_adres
    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2024"):
        cfg.kwota_przychodu_2024
    with pytest.raises(KonfiguracjaError, match="kod_urzedu_skarbowego"):
        cfg.kod_urzedu_skarbowego
    # Status VAT z przykładu to „niezarejestrowany”, bo przykład nie ma rejestracji VAT-R.
    assert cfg.status_vat == "niezarejestrowany"
