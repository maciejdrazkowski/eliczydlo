"""Fabryka dla uvicorn zakłada to samo co lokalny start: tokeny w dzienniku są maskowane, a dostęp wyłączony."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.strona import aplikacja


@pytest.fixture
def czysta_fabryka_logow() -> Iterator[None]:
    # Fabryka rekordów jest globalna, więc poprzedni test mógł już ją zabezpieczyć. Ten test zaczyna od zwykłej.
    dawna = logging.getLogRecordFactory()
    logging.setLogRecordFactory(logging.LogRecord)
    yield
    logging.setLogRecordFactory(dawna)


def test_fabryka_serwerowa_maskuje_tokeny_i_wylacza_dziennik_dostepu(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    czysta_fabryka_logow: None,
) -> None:
    rejestr = tmp_path / "rejestr.toml"
    config = tmp_path / "config.toml"
    config.write_text(
        '[strona]\norigin = "https://ksiegi.example"\nbaza_kont = "konta.db"\nrp_id = "ksiegi.example"\n',
        encoding="utf-8",
    )
    poswiadczenia = tmp_path / "poswiadczenia"
    poswiadczenia.mkdir()
    (poswiadczenia / "totp_klucz").write_text("ab" * 32, encoding="ascii")
    (poswiadczenia / "sesja_klucz").write_text("cd" * 32, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(poswiadczenia))
    monkeypatch.setenv("ELICZYDLO_REJESTR", str(rejestr))
    monkeypatch.setenv("ELICZYDLO_CONFIG", str(config))
    # Wyłączony dziennik dostępu z poprzedniego testu nie może ukryć tego, czy fabryka go wyłącza.
    monkeypatch.setattr(logging.getLogger("uvicorn.access"), "disabled", False)

    aplikacja.utworz_serwerowa()

    assert logging.getLogger("uvicorn.access").disabled is True
    with caplog.at_level(logging.INFO, logger="proba.adresu"):
        logging.getLogger("proba.adresu").info("Żądanie: %s %s", "GET", "/logowanie/link/SEKRET123abc")
    assert "SEKRET123abc" not in caplog.text
    assert "/logowanie/link/***" in caplog.text
