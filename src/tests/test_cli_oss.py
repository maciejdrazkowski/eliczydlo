"""Polecenia `oss` z wiersza poleceń na świeżym podmiocie (procedura OSS, art. 130a-130c ustawy o VAT).

Ścieżka: `main()` -> `_polecenie_oss` -> `klienci.polecenia` -> `uslugi.oss`. Kwoty w tekście to te,
które policzono ręcznie w `test_oss.py` (kurs EBC 4,25 zł/EUR z 31.03.2027, fikcyjny w teście)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy


class _DzisiajPoKwartale(date):
    """Zegar komputera w teście: 25.04.2027, po końcu I kwartału i po złożeniu z 20.04.2027."""

    @classmethod
    def today(cls) -> date:
        return date(2027, 4, 25)


@pytest.fixture
def plik_config(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa JDG",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    return wynik.plik_config


def _oss(plik: Path, *argv: str) -> int:
    return main(["--config", str(plik), "oss", *argv])


def test_oss_zarejestruj_kurs_deklaracja_zloz_przez_cli(plik_config: Path, capsys, monkeypatch):
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKwartale)
    assert _oss(plik_config, "zarejestruj", "--data", "2026-12-01") == 0
    assert "rejestracja od 2026-12-01 zapisana" in capsys.readouterr().out

    assert _oss(plik_config, "zarejestruj", "--data", "2027-01-01") == 1
    assert "już zarejestrowany" in capsys.readouterr().out

    assert _oss(plik_config, "kurs-ebc", "--dzien", "2027-03-31", "--kurs", "4,25", "--zrodlo", "test") == 0
    capsys.readouterr()

    assert _oss(plik_config, "stan", "--na-dzien", "2027-03-31") == 0
    stan = capsys.readouterr().out
    assert "Rejestracja OSS: 2026-12-01" in stan
    assert "Próg przekroczony: nie" in stan

    assert _oss(plik_config, "deklaracja", "--rok", "2027", "--kwartal", "1") == 0
    dekl = capsys.readouterr().out
    assert "Termin złożenia: 2027-04-30" in dekl
    assert "Brak sprzedaży w procedurze OSS" in dekl

    assert _oss(plik_config, "zloz", "--rok", "2027", "--kwartal", "1", "--zlozono", "2027-04-20") == 0
    assert "Złożenie VIU-DO odnotowane" in capsys.readouterr().out


def test_oss_zla_data_to_odmowa_bez_zapisu(plik_config: Path, capsys):
    assert _oss(plik_config, "zarejestruj", "--data", "01.12.2026") == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out
