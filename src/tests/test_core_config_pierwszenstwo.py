"""Testy kolejności pierwszeństwa źródeł `config.toml` w `config.wczytaj`
(sekcja bezpieczeństwa dodana po incydencie: izolowany
katalog testowy w scratch i tak trafił w prawdziwe repo, bo szukanie w
górę od lokalizacji pakietu zawsze je znajdowało).

Wymagana kolejność: `sciezka_config` (--config) > `katalog_glowny`
(istniejące API) > `ELICZYDLO_CONFIG` (zmienna środowiskowa) >
szukanie w górę od pakietu (dotychczasowe zachowanie, ostatni wybór).

Każdy poziom jest testowany przez stworzenie MINIMALNEGO, odrębnego
config.toml z sentinelem w [firma] nip — jeśli test przechodzi, wiadomo
DOKŁADNIE który plik został wybrany, nie tylko że "coś się wczytało"."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config
from tests.stare_fikstury import REPO_ROOT


def _zapisz_config(katalog: Path, nip_sentinel: str) -> Path:
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{nip_sentinel}"\n\n[sciezki]\nbaza_danych = "dane/k.db"\n',
        encoding="utf-8",
    )
    return plik


def test_sciezka_config_ma_najwyzszy_priorytet(tmp_path, monkeypatch):
    plik_glowny = _zapisz_config(tmp_path / "jawna-sciezka", "SENTINEL-SCIEZKA-CONFIG")
    plik_katalog = _zapisz_config(tmp_path / "katalog-glowny", "SENTINEL-KATALOG-GLOWNY")
    monkeypatch.setenv(config.ZMIENNA_SRODOWISKOWA_CONFIG, str(_zapisz_config(tmp_path / "env", "SENTINEL-ENV")))

    # Wszystkie trzy źródła podane naraz — musi wygrać sciezka_config.
    cfg = config.wczytaj(katalog_glowny=plik_katalog.parent, sciezka_config=plik_glowny)
    assert cfg.firma_nip == "SENTINEL-SCIEZKA-CONFIG"
    assert cfg.katalog_glowny == plik_glowny.parent


def test_katalog_glowny_wygrywa_z_env_var(tmp_path, monkeypatch):
    plik_katalog = _zapisz_config(tmp_path / "katalog-glowny", "SENTINEL-KATALOG-GLOWNY")
    monkeypatch.setenv(config.ZMIENNA_SRODOWISKOWA_CONFIG, str(_zapisz_config(tmp_path / "env", "SENTINEL-ENV")))

    cfg = config.wczytaj(katalog_glowny=plik_katalog.parent)
    assert cfg.firma_nip == "SENTINEL-KATALOG-GLOWNY"


def test_env_var_uzywana_gdy_brak_jawnych_argumentow(tmp_path, monkeypatch):
    plik_env = _zapisz_config(tmp_path / "env", "SENTINEL-ENV")
    monkeypatch.setenv(config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik_env))

    cfg = config.wczytaj()
    assert cfg.firma_nip == "SENTINEL-ENV"
    assert cfg.katalog_glowny == plik_env.parent
    # Dowód, że NIE poszło do prawdziwego repo mimo braku jawnych argumentów.
    assert cfg.katalog_glowny != REPO_ROOT


def test_env_var_wygrywa_z_niejawnym_szukaniem_w_gore(tmp_path, monkeypatch):
    # To jest dokładnie scenariusz błędu: wywołanie BEZ żadnego
    # jawnego argumentu funkcji (tak jak stare `core_config.wczytaj`
    # w CLI) — jedyną barierą przed trafieniem w prawdziwe repo ma być
    # zmienna środowiskowa, nie pamięć programisty.
    plik_env = _zapisz_config(tmp_path / "env", "SENTINEL-NIE-PRAWDZIWE-REPO")
    monkeypatch.setenv(config.ZMIENNA_SRODOWISKOWA_CONFIG, str(plik_env))

    cfg = config.wczytaj()
    assert cfg.firma_nip != "1122003017"  # NIP z prawdziwego config.toml repo
    assert cfg.firma_nip == "SENTINEL-NIE-PRAWDZIWE-REPO"


def test_brak_wszystkich_jawnych_zrodel_spada_do_szukania_w_gore(monkeypatch):
    monkeypatch.delenv(config.ZMIENNA_SRODOWISKOWA_CONFIG, raising=False)
    cfg = config.wczytaj()
    assert cfg.katalog_glowny == REPO_ROOT
    assert cfg.firma_nip == "1122003017"


def test_sciezka_config_nieistniejaca_rzuca_czytelny_blad(tmp_path):
    with pytest.raises(KonfiguracjaError, match="--config"):
        config.wczytaj(sciezka_config=tmp_path / "nie-ma-takiego-pliku.toml")


def test_env_var_nieistniejaca_sciezka_rzuca_czytelny_blad(tmp_path, monkeypatch):
    monkeypatch.setenv(
        config.ZMIENNA_SRODOWISKOWA_CONFIG, str(tmp_path / "nie-ma-takiego-pliku.toml")
    )
    with pytest.raises(KonfiguracjaError, match=config.ZMIENNA_SRODOWISKOWA_CONFIG):
        config.wczytaj()
