"""Pokrycie kolumn kwotowych (`scripts/pokrycie_kwot.py`) na fikcyjnych zapisach firm.

Zapisy imituje się plikami JSON w katalogu tymczasowym, tak jak krok `przeniesienie` w grupa.yml.
Jedyna kolumna kwotowa modułu pcc to `czynnosc_cywilnoprawna.wartosc_grosze`, policzona ręcznie z `pcc.toml`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCIEZKA_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import pokrycie_kwot  # noqa: E402

from eliczydlo.przeniesienie.gotowosc import Gotowosc  # noqa: E402
from eliczydlo.silnik.wybor import Gdy  # noqa: E402

PCC = "czynnosc_cywilnoprawna.wartosc_grosze"


def _zapis(katalog: Path, nazwa: str, pokryte: list[str]) -> None:
    folder = katalog / nazwa
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pelna.json").write_text(json.dumps({"pokryte": pokryte, "bez_wartosci": []}), encoding="utf-8")


def test_wymagane_pcc_to_jedna_kolumna_kwotowa() -> None:
    assert pokrycie_kwot.wymagane(["pcc"]) == frozenset({PCC})


def test_kolumna_z_wartoscia_w_jednej_firmie_przechodzi(tmp_path: Path) -> None:
    _zapis(tmp_path, "pokrycie-F01-linux", [PCC])
    _zapis(tmp_path, "pokrycie-F05-linux", [])

    assert pokrycie_kwot.main([str(tmp_path), "--czesciowe", "pcc"]) == 0


def test_kolumna_bez_wartosci_we_wszystkich_firmach_czerwieni(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _zapis(tmp_path, "pokrycie-F01-linux", [])
    _zapis(tmp_path, "pokrycie-F05-linux", [])

    assert pokrycie_kwot.main([str(tmp_path), "--czesciowe", "pcc"]) == 1
    assert PCC in capsys.readouterr().out


def test_brak_zapisow_czerwieni(tmp_path: Path) -> None:
    assert pokrycie_kwot.main([str(tmp_path), "--czesciowe", "pcc"]) == 1


def test_kolumna_gotowego_modulu_jest_wymagana(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Gotowy moduł dokłada swoje kolumny do wymaganych. Tu pcc jest gotowy, a zapisy pokrywają tylko rdzen.
    monkeypatch.setattr(pokrycie_kwot, "GOTOWE", (Gotowosc("pcc", Gdy()),))
    _zapis(tmp_path, "pokrycie-F01-linux", sorted(pokrycie_kwot.wymagane(["rdzen"])))

    assert pokrycie_kwot.main([str(tmp_path), "--czesciowe", "rdzen"]) == 1
    assert PCC in capsys.readouterr().out


def test_gotowy_modul_bez_opisu_jest_pominiety_z_komunikatem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pokrycie_kwot, "GOTOWE", (Gotowosc("szkic_bez_opisu", Gdy()),))
    _zapis(tmp_path, "pokrycie-F01-linux", [PCC])

    assert pokrycie_kwot.main([str(tmp_path), "--czesciowe", "pcc"]) == 0
    assert "pominięto moduł szkic_bez_opisu" in capsys.readouterr().out


def test_nazwa_czesciowa_bez_opisu_odmawia(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Literówka w `--czesciowe` nie może zmniejszyć listy wymaganych kolumn do zera.
    _zapis(tmp_path, "pokrycie-F01-linux", [PCC])

    assert pokrycie_kwot.main([str(tmp_path), "--czesciowe", "pcc_literowka"]) == 1
    wyjscie = capsys.readouterr().out
    assert "::error::moduł pcc_literowka z --czesciowe nie ma opisu" in wyjscie
    assert "pokryte" not in wyjscie
