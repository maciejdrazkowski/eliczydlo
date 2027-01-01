"""Adapter `wyslij_pliki_do_celow` robi to
samo co `eliczydlo backup pliki`: te same wywołania rclone w tej samej
kolejności i ten sam wpis `backup_pliki` w dzienniku zdarzeń (reguła 4
README.md). Fałszywy rclone i drzewo z `test_uslugi_backup_pliki.py`."""

from __future__ import annotations

import subprocess

from eliczydlo.core import config as core_config
from eliczydlo.klienci import polecenia, sesja
from tests.stare_fikstury import kontekst_testowy
from tests.test_uslugi_backup_pliki import (  # noqa: F401 — `repo` to fikstura
    _dziennik,
    _falszywe_rclone,
    _uruchom,
    repo,
)


def test_adapter_i_cli_robia_ta_sama_kopie_plikow(repo, monkeypatch):
    z_cli: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(z_cli))
    assert _uruchom(repo, "backup", "pliki") == 0

    z_okna: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(z_okna))
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        wynik = polecenia.wyslij_pliki_do_celow(cfg, conn, kontekst=kontekst_testowy())
    finally:
        conn.close()

    assert z_okna == z_cli
    assert wynik
    wpisy = _dziennik(repo, "backup_pliki")
    assert len(wpisy) == 2
    assert wpisy[0]["dane_po"] == wpisy[1]["dane_po"]
