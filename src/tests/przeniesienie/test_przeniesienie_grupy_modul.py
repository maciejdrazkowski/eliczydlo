"""Kroki przeniesienia w skrypcie grupy wołają moduł wiersza poleceń, który zna polecenie `przeniesienie`."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SRC = Path(__file__).resolve().parents[2]
SKRYPT = SRC / "scripts" / "przeniesienie_grupy.py"


def _zaladuj_skrypt() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("przeniesienie_grupy", SKRYPT)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    # Dataclass z `from __future__ import annotations` szuka modułu w `sys.modules`.
    sys.modules["przeniesienie_grupy"] = modul
    specyfikacja.loader.exec_module(modul)
    return modul


class _Odpowiedz:
    returncode = 0
    stdout = '{"wersja": 1, "stan": "wykonane"}'


def test_cli_woła_wejscie_cli_z_podpolecenim_przeniesienie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skrypt = _zaladuj_skrypt()
    wywolania: list[list[str]] = []

    def uruchom(argv: list[str], **_kwargs: object) -> _Odpowiedz:
        wywolania.append(argv)
        return _Odpowiedz()

    monkeypatch.setattr(skrypt.subprocess, "run", uruchom)

    kod, dane = skrypt._cli(tmp_path / "config.toml", {}, "sprawdz", "--dane", "wybory.json")

    (argv,) = wywolania
    assert argv[1:4] == ["-m", "eliczydlo.wejscie_cli", "przeniesienie"]
    assert argv[4] == "sprawdz"
    assert kod == 0
    assert dane == {"wersja": 1, "stan": "wykonane"}


def test_wejscie_cli_zna_polecenie_przeniesienie() -> None:
    wynik = subprocess.run(
        [sys.executable, "-m", "eliczydlo.wejscie_cli", "przeniesienie", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=SRC,
        check=False,
    )

    assert wynik.returncode == 0, wynik.stderr
    assert "cofnij" in wynik.stdout
