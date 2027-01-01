"""Wiersz poleceń składa `HTTPS_PROXY` z poświadczenia systemd.

Timery `eliczydlo-ksef-pull-<NIP>` / `eliczydlo-backup-<NIP>` i wrapper `eliczydlo`
uruchamiają `python -m eliczydlo` z `IPAddressDeny=any`: jedyna droga do KSeF i Drive to
proxy na 127.0.0.1:3129 z hasłem z `$CREDENTIALS_DIRECTORY/proxy_haslo`. Testy idą od strony
odbiorcy: `main` z prawdziwym plikiem configu, a zmienną sprawdza podproces (tak jak zobaczy
ją `rclone` uruchomiony przez `core.backup`).

MUTACJA-DOWOD: usunięcie wywołania `ustaw_proxy_jesli_jest_poswiadczenie` z `__main__._uruchom`
czerwieni `test_systemd_z_plikiem_podproces_widzi_proxy`; warunek `zrodlo != ZRODLO_SYSTEMD`
zamieniony na `False` w `klienci/sesja.py` czerwieni `test_dpapi_nic_nie_ustawia`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.klienci import sesja
from tests.stare_fikstury import NIP_TESTOWY

HASLO = "ta:jne@has/lo %"
ZAKODOWANE = "ta%3Ajne%40has%2Flo%20%25"


def _config(tmp_path: Path, zrodlo: str | None) -> Path:
    sekrety = "" if zrodlo is None else f'[sekrety]\nzrodlo = "{zrodlo}"\n'
    plik = tmp_path / "config.toml"
    plik.write_bytes(
        (
            "[firma]\n"
            'nazwa = "Testowa Firma"\n'
            f'nip = "{NIP_TESTOWY}"\n'
            'forma_prawna = "jdg"\n'
            "[podatnik]\n"
            'imie = "Jan"\n'
            'nazwisko = "Testowy"\n'
            "[dzialalnosc]\n"
            "data_rozpoczecia = 2026-07-14\n"
            "[sciezki]\n"
            'baza_danych = "dane/eliczydlo.db"\n'
            'eksport = "dane/eksport"\n'
            "[ksef]\n"
            'srodowisko_domyslne = "test"\n'
            "[baza]\n"
            "migracja_przy_starcie = false\n"
            "[backup]\n"
            'zrzuty_katalog_lokalny = "dane/backup"\n' + sekrety
        ).encode("utf-8")
    )
    return plik


@pytest.fixture
def czyste_proxy(monkeypatch):
    """HTTPS_PROXY nieobecne na starcie i przywrócone po teście (setenv+delenv zapisują stan)."""
    monkeypatch.setenv("HTTPS_PROXY", "-")
    monkeypatch.delenv("HTTPS_PROXY")


def _proxy_w_podprocesie() -> str:
    wynik = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ.get('HTTPS_PROXY', 'BRAK'))"],
        capture_output=True,
        text=True,
        check=True,
    )
    return wynik.stdout.strip()


def _poswiadczenia(tmp_path: Path, monkeypatch, *, z_plikiem: bool) -> None:
    katalog = tmp_path / "creds"
    katalog.mkdir()
    if z_plikiem:
        (katalog / "proxy_haslo").write_bytes(HASLO.encode() + b"\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))


def test_systemd_z_plikiem_podproces_widzi_proxy(tmp_path, monkeypatch, czyste_proxy):
    plik = _config(tmp_path, "systemd-credentials")
    _poswiadczenia(tmp_path, monkeypatch, z_plikiem=True)
    assert main(["--config", str(plik), "serwis", "migruj"]) == 0
    assert _proxy_w_podprocesie() == f"http://eliczydlo:{ZAKODOWANE}@127.0.0.1:3129"


def test_systemd_bez_pliku_brak_proxy_a_polecenie_lokalne_dziala(tmp_path, monkeypatch, czyste_proxy):
    plik = _config(tmp_path, "systemd-credentials")
    _poswiadczenia(tmp_path, monkeypatch, z_plikiem=False)
    assert main(["--config", str(plik), "serwis", "migruj"]) == 0
    assert (tmp_path / "dane" / "eliczydlo.db").is_file()  # skutek polecenia lokalnego
    assert _proxy_w_podprocesie() == "BRAK"


@pytest.mark.parametrize("zrodlo", ["dpapi", None])
def test_dpapi_nic_nie_ustawia(tmp_path, monkeypatch, czyste_proxy, zrodlo):
    """Laptop (i config bez klucza `zrodlo`): nic się nie zmienia, nawet gdyby proces miał
    katalog poświadczeń z hasłem proxy."""
    plik = _config(tmp_path, zrodlo)
    _poswiadczenia(tmp_path, monkeypatch, z_plikiem=True)
    assert main(["--config", str(plik), "serwis", "migruj"]) == 0
    assert _proxy_w_podprocesie() == "BRAK"


def test_systemd_puste_haslo_to_odmowa(tmp_path, monkeypatch, czyste_proxy, capsys):
    plik = _config(tmp_path, "systemd-credentials")
    _poswiadczenia(tmp_path, monkeypatch, z_plikiem=False)
    (tmp_path / "creds" / "proxy_haslo").write_bytes(b"\n")
    assert main(["--config", str(plik), "serwis", "migruj"]) == 1
    assert "puste" in capsys.readouterr().out
    assert not (tmp_path / "dane").exists()  # odmowa przed poleceniem


def test_funkcja_zwraca_adres_bez_hasla(tmp_path, monkeypatch, czyste_proxy):
    from eliczydlo.core import config as core_config

    cfg = core_config.wczytaj(sciezka_config=_config(tmp_path, "systemd-credentials"))
    _poswiadczenia(tmp_path, monkeypatch, z_plikiem=True)
    assert sesja.ustaw_proxy_jesli_jest_poswiadczenie(cfg) == "http://127.0.0.1:3129"
