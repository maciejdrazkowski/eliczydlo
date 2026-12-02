"""Testy ładowania config.toml (core.config)."""

from __future__ import annotations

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
