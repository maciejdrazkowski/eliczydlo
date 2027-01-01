"""Pasek kopii pokazuje datę kopii, którą otwarto.

Kopia i jej katalog są atrapami. Dane są fikcyjne, a pliki leżą w katalogu tymczasowym.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import rama
from eliczydlo.strona.kopia import StanKopii
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony


def _ustawienia(tmp_path: Path, tryb: Tryb) -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=tryb,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin="http://127.0.0.1:43127",
        stan=tmp_path / "stan",
        zegar=Zegar(staly=datetime(2027, 1, 1, 12, 0, tzinfo=WARSZAWA)),
    )


def _config_firmy(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnip = "1122004005"\n', encoding="utf-8")
    return config


def test_pasek_kopii_ma_date_otwartej_kopii(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kopia = StanKopii(
        plik=tmp_path / "kopia.zip",
        pobrano=datetime(2026, 12, 30, 9, 15),
        sha256="0" * 64,
        rozmiar=1,
    )
    monkeypatch.setattr(rama, "katalog_kopii", lambda _plik: tmp_path)
    monkeypatch.setattr(rama, "ostatnia_kopia", lambda _katalog, _nip: kopia)

    assert rama._napis_kopii(_ustawienia(tmp_path, Tryb.KOPIA), _config_firmy(tmp_path)) == "Tylko do odczytu. Kopia z 30.12.2026 09:15."


def test_pasek_kopii_bez_kopii_nie_ma_daty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rama, "katalog_kopii", lambda _plik: tmp_path)
    monkeypatch.setattr(rama, "ostatnia_kopia", lambda _katalog, _nip: None)

    assert rama._napis_kopii(_ustawienia(tmp_path, Tryb.KOPIA), _config_firmy(tmp_path)) == "Tylko do odczytu."


def test_pasek_kopii_bez_firmy_w_sesji_nie_ma_daty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kopia = StanKopii(
        plik=tmp_path / "kopia.sqlite",
        pobrano=datetime(2026, 12, 30, 9, 15),
        sha256="0" * 64,
        rozmiar=1,
    )
    monkeypatch.setattr(rama, "katalog_kopii", lambda _plik: tmp_path)
    monkeypatch.setattr(rama, "ostatnia_kopia", lambda _katalog, _nip: kopia)

    assert rama._napis_kopii(_ustawienia(tmp_path, Tryb.KOPIA), None) == "Tylko do odczytu."


def test_pasek_kopii_poza_trybem_kopii_jest_pusty(tmp_path: Path) -> None:
    assert rama._napis_kopii(_ustawienia(tmp_path, Tryb.LOKALNY), None) == ""
