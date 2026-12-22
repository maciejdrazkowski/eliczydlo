"""Testy ładowania config.toml (core.config)."""

from __future__ import annotations

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config
from tests.conftest import REPO_ROOT


def test_znajdz_katalog_glowny_znajduje_repo_root():
    root = config.znajdz_katalog_glowny(REPO_ROOT / "src" / "eliczydlo" / "core")
    assert root == REPO_ROOT


def test_wczytaj_zly_toml_odmawia_komunikatem_o_pliku(tmp_path):
    """Błąd składni w config.toml to odmowa KonfiguracjaError, którą ekran awaryjny pokazuje
    z instrukcją. Surowy tomllib.TOMLDecodeError zabijał start jako „Nieoczekiwany błąd”.
    Plik w cp1250 (np. zapisany przez Notatnik) to ta sama odmowa, bo nie jest UTF-8."""
    plik = tmp_path / "config.toml"
    plik.write_text('[firma]\nnazwa = "Firma bez zamknięcia\n', encoding="utf-8")
    with pytest.raises(KonfiguracjaError) as blad:
        config.wczytaj(sciezka_config=plik)
    assert blad.value.kod == "konfiguracja.zly_toml"
    assert str(plik) in str(blad.value)

    plik.write_bytes(b'[firma]\nnazwa = "\xb3\xf3d\xba"\n')
    with pytest.raises(KonfiguracjaError) as kodowanie:
        config.wczytaj(sciezka_config=plik)
    assert kodowanie.value.kod == "konfiguracja.zly_toml"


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


def test_config_bez_sekcji_dzialalnosc_odmawia_komunikatem_a_nie_keyerror(tmp_path):
    # Config bez [dzialalnosc] to brak daty startu: odmowa z kodem i instrukcją, nie surowy KeyError.
    cfg = config.Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    with pytest.raises(KonfiguracjaError) as blad:
        cfg.data_rozpoczecia
    assert blad.value.kod == "konfiguracja.data_rozpoczecia"
    assert cfg.data_zakonczenia is None
