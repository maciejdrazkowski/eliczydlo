"""Start strony bez argumentów (`uvicorn --factory`) i ustawienia `[web]`.

Produkcja woła `utworz_aplikacje` bez argumentów: config z
`ELICZYDLO_CONFIG`, rejestr z `ELICZYDLO_REJESTR`, klucze z
`$CREDENTIALS_DIRECTORY`. Brak czegokolwiek to odmowa startu (reguła 5).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.uslugi import rejestr_podmiotow
from eliczydlo.web.aplikacja import utworz_aplikacje
from eliczydlo.web.ustawienia import (

    POSWIADCZENIE_SESJI,
    POSWIADCZENIE_TOTP,
    UstawieniaWeb,
    ustawienia_kont,
)
from tests.stare_fikstury import REPO_ROOT


@pytest.fixture
def srodowisko(podmiot_web: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    poswiadczenia = tmp_path / "credentials"
    poswiadczenia.mkdir()
    (poswiadczenia / POSWIADCZENIE_TOTP).write_bytes(b"ab" * 32)
    (poswiadczenia / POSWIADCZENIE_SESJI).write_bytes(b"cd" * 32 + b"\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    monkeypatch.setenv(core_config.ZMIENNA_SRODOWISKOWA_CONFIG, str(podmiot_web))
    return poswiadczenia


def test_start_bez_argumentow_z_srodowiska(srodowisko):
    app = utworz_aplikacje()
    ust = app.state.ustawienia
    assert ust.klucz_totp == bytes.fromhex("ab" * 32)
    assert ust.klucz_sesji == bytes.fromhex("cd" * 32)
    assert repr(ust.klucz_totp) not in repr(ust) and repr(ust.klucz_sesji) not in repr(ust)


@pytest.mark.parametrize(
    "zmienna", ["CREDENTIALS_DIRECTORY", core_config.ZMIENNA_SRODOWISKOWA_CONFIG, rejestr_podmiotow.ZMIENNA_REJESTR]
)
def test_brak_zmiennej_srodowiskowej_to_odmowa(srodowisko, monkeypatch, zmienna):
    monkeypatch.delenv(zmienna)
    with pytest.raises(KonfiguracjaError, match=zmienna):
        utworz_aplikacje()


@pytest.mark.parametrize("nazwa", [POSWIADCZENIE_TOTP, POSWIADCZENIE_SESJI])
def test_brak_albo_zly_klucz_to_odmowa(srodowisko, nazwa):
    plik = srodowisko / nazwa
    plik.write_bytes(b"za-krotki")
    with pytest.raises(KonfiguracjaError, match="64 znaki"):
        utworz_aplikacje()
    plik.unlink()
    with pytest.raises(KonfiguracjaError, match=nazwa):
        utworz_aplikacje()


# `wczytaj` wymaga przy każdym starcie `[firma] nip` i `[sciezki] baza_danych`, więc bez nich odmawia
# przed sprawdzeniem `[web]`. Test ma sprawdzać tylko `[web]`, a podmiot dokleja się tu jako tło.
_PODMIOT = '[firma]\nnip = "1122003017"\n\n[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n\n'


def _cfg(tmp_path: Path, web: str) -> core_config.Konfiguracja:
    plik = tmp_path / "config.toml"
    plik.write_bytes((_PODMIOT + web).encode("utf-8"))
    return core_config.wczytaj(sciezka_config=plik)


@pytest.mark.parametrize(
    "web",
    [
        "",
        '[web]\nrp_id = "eliczydlo.kowalski.example"\norigin = "https://eliczydlo.kowalski.example"\n',
        '[web]\nbaza_kont = "dane/web.db"\norigin = "https://eliczydlo.kowalski.example"\n',
        '[web]\nbaza_kont = "dane/web.db"\nrp_id = "eliczydlo.kowalski.example"\n',
        '[web]\nbaza_kont = ""\nrp_id = "x"\norigin = "https://x"\n',
    ],
    ids=["bez-sekcji", "bez-bazy", "bez-rp-id", "bez-origin", "pusta-baza"],
)
def test_brak_klucza_web_to_odmowa(tmp_path, web):
    with pytest.raises(KonfiguracjaError, match=r"\[web\]"):
        ustawienia_kont(_cfg(tmp_path, web))


@pytest.mark.parametrize(
    "origin",
    ["http://eliczydlo.kowalski.example", "https://inna.example", "https://eliczydlo.kowalski.example/sciezka"],
)
def test_origin_niezgodny_z_rp_id_to_odmowa(tmp_path, origin):
    web = f'[web]\nbaza_kont = "dane/web.db"\nrp_id = "eliczydlo.kowalski.example"\norigin = "{origin}"\n'
    with pytest.raises(KonfiguracjaError, match="origin"):
        ustawienia_kont(_cfg(tmp_path, web))


def test_baza_kont_wzgledem_katalogu_configu(tmp_path):
    web = '[web]\nbaza_kont = "dane/web.db"\nrp_id = "eliczydlo.kowalski.example"\norigin = "https://eliczydlo.kowalski.example/"\n'
    ust = ustawienia_kont(_cfg(tmp_path, web))
    assert ust.baza_kont == tmp_path / "dane" / "web.db"
    assert ust.origin == "https://eliczydlo.kowalski.example"


def test_config_serwera_ma_kompletna_sekcje_web():
    cfg = core_config.wczytaj(sciezka_config=REPO_ROOT / "deploy" / "config-serwer.toml")
    ust = ustawienia_kont(cfg)
    assert ust.rp_id == "eliczydlo.kowalski.example"
    assert ust.origin == "https://eliczydlo.kowalski.example"
    assert ust.baza_kont == REPO_ROOT / "deploy" / "dane" / "web.db"  # na serwerze: /var/lib/eliczydlo/dane/web.db


def test_config_laptopa_bez_sekcji_web_dalej_sie_wczytuje():
    """Okno i CLI na laptopie nie wymagają `[web]` — wymaga jej dopiero start strony."""
    cfg = core_config.wczytaj(sciezka_config=REPO_ROOT / "config.toml")
    assert "web" not in cfg.dane_surowe
    with pytest.raises(KonfiguracjaError):
        ustawienia_kont(cfg)


def test_klucz_innej_dlugosci_odrzucony_w_ustawieniach(ustawienia):
    with pytest.raises(KonfiguracjaError, match="32 bajty"):
        UstawieniaWeb(cfg=ustawienia.cfg, konta=ustawienia.konta, klucz_totp=b"x" * 16, klucz_sesji=b"y" * 32)
