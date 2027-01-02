"""Sprawdzenie pliku kopii bez ksiąg z wiersza poleceń: stany BRAK i ZAGUBIONA oddają wynik i nie otwierają firmy."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo import wejscie_cli
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.stan_firmy import StanZnacznika, Znacznik, zapisz_znacznik
from eliczydlo.wejscie_cli import main

SEKCJA_BAZY = '[sciezki]\nbaza_danych = "eliczydlo.db"\n'


@pytest.fixture(autouse=True)
def _bez_srodowiska_i_szukania(monkeypatch: pytest.MonkeyPatch) -> None:
    # Wynik nie może zależeć od zmiennej w środowisku CI ani od config.toml wyżej w drzewie.
    monkeypatch.delenv("ELICZYDLO_CONFIG", raising=False)
    monkeypatch.setattr(wejscie_cli, "_szukaj_w_gore", lambda _start: None)


def _kopia(pliki: Path) -> Path:
    """Plik kopii z migracjami, zrobiony z fikcyjnej bazy w katalogu tymczasowym."""
    pliki.mkdir(exist_ok=True)
    zrodlo = otworz(pliki / "zrodlo.sqlite")
    migruj(zrodlo, teraz=datetime(2027, 3, 1, 8, 0, tzinfo=UTC))
    kopia = pliki / "kopia.sqlite"
    zrodlo.execute("VACUUM INTO ?", (str(kopia),))
    zrodlo.close()
    return kopia


def _config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(SEKCJA_BAZY, encoding="utf-8")
    return config


def test_brak_firmy_sprawdza_plik_kopii_bez_otwierania_bazy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Stan BRAK: config jest, firmy w nowym programie jeszcze nie ma, a polecenie nie czyta bazy firmy.
    config = _config(tmp_path)
    kopia = _kopia(tmp_path / "pliki")
    przed = sorted(plik.name for plik in tmp_path.iterdir())

    kod = main(["rdzen", "kopia-sprawdz-plik", "--sciezka", str(kopia), "--config", str(config), "--json"])

    assert kod == 0
    odpowiedz = json.loads(capsys.readouterr().out)
    assert odpowiedz["stan"] == "wykonane"
    assert odpowiedz["wynik"]["udane"] is True
    assert odpowiedz["wynik"]["porownano"] is False
    assert not (tmp_path / "eliczydlo.db").exists()
    assert sorted(plik.name for plik in tmp_path.iterdir()) == przed


def test_zagubiona_firma_sprawdza_plik_kopii_bez_otwierania_bazy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Stan ZAGUBIONA: znacznik przełączenia jest, a nowego pliku firmy brak. Polecenie nie może go zakładać.
    config = _config(tmp_path)
    zapisz_znacznik(
        tmp_path / "eliczydlo.db",
        Znacznik(StanZnacznika.PRZELACZONO, None, None, None, None, None, None),
    )
    kopia = _kopia(tmp_path / "pliki")
    przed = sorted(plik.name for plik in tmp_path.iterdir())

    kod = main(["rdzen", "kopia-sprawdz-plik", "--sciezka", str(kopia), "--config", str(config), "--json"])

    assert kod == 0
    odpowiedz = json.loads(capsys.readouterr().out)
    assert odpowiedz["stan"] == "wykonane"
    assert odpowiedz["wynik"]["udane"] is True
    assert not (tmp_path / "eliczydlo.db").exists()
    assert sorted(plik.name for plik in tmp_path.iterdir()) == przed
