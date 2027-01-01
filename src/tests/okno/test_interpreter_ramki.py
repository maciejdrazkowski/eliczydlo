"""Interpreter ramki, tryb `--ramka` i kolejność argumentów strony (kontrakt FG, rozdz. 7 i 8).

Test nie uruchamia procesów. Ścieżki instalacji są w katalogu tymczasowym, a `sys.executable` jest podmieniony.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from eliczydlo.okno import ramka, wybor
from eliczydlo.okno.wybor import Program, WyborProgramu


@pytest.fixture
def instalacja(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Układ `<W>/venv/bin/python` z `<W>/okno/bin/python` obok, jak po instalacji na Linuksie."""
    w = tmp_path / "biezace"
    (w / "venv" / "bin").mkdir(parents=True)
    (w / "okno" / "bin").mkdir(parents=True)
    (w / "venv" / "bin" / "python").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(w / "venv" / "bin" / "python"))
    monkeypatch.setattr(sys, "platform", "linux")
    return w


def test_linux_ramka_idzie_interpreterem_okna_z_instalacji(instalacja: Path) -> None:
    okno = instalacja / "okno" / "bin" / "python"
    okno.write_text("", encoding="utf-8")
    assert wybor._polecenie_ramki() == (str(okno), str(wybor._RAMKA))


def test_linux_bez_okna_nie_ma_interpretera_ramki(instalacja: Path) -> None:
    # Bez `<W>/okno` ramka działa tylko w przeglądarce, więc wybór nie zgaduje innego interpretera.
    assert wybor._polecenie_ramki() is None


def test_windows_ramka_to_ten_sam_exe_z_trybem_ramka(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe = tmp_path / "eliczydlo-okno.exe"
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "platform", "win32")
    assert wybor._polecenie_ramki() == (str(exe), "--ramka")


def test_windows_strona_to_eliczydlo_exe_obok_okna(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "executable", str(tmp_path / "eliczydlo-okno.exe"))
    monkeypatch.setattr(sys, "platform", "win32")
    assert wybor._program_strony() == (str(tmp_path / "eliczydlo.exe"),)


def test_linux_strona_to_wejscie_cli_w_tym_samym_venv(instalacja: Path) -> None:
    assert wybor._program_strony() == (sys.executable, "-m", "eliczydlo.wejscie_cli")


def test_argumenty_strony_maja_podpolecenie_na_poczatku_i_opcje_po_nim(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    wybrany = WyborProgramu(Program.NOWY, config, nowe_ksiegi=True)
    assert wybor._argumenty_strony(wybrany, kopia=False) == (
        "strona-lokalna",
        "--config",
        str(config),
        "--nowe-ksiegi",
    )
    assert wybor._argumenty_strony(WyborProgramu(Program.NOWY, None, False), kopia=True) == (
        "strona-lokalna",
        "--kopia",
    )


def test_main_z_ramka_przekazuje_reszte_argv_do_ramki(monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania: list[list[str]] = []
    monkeypatch.setattr(ramka, "main", lambda argv: wywolania.append(argv) or 7)
    assert wybor.main(["--ramka", "--przegladarka", "--", "P", "--", "strona-lokalna"]) == 7
    assert wywolania == [["--przegladarka", "--", "P", "--", "strona-lokalna"]]


def test_ramka_rozbija_argv_na_opcje_program_i_argumenty() -> None:
    opcje, program, argumenty = ramka._rozbij_polecenie(
        ["--przegladarka", "--", "python", "-m", "eliczydlo.wejscie_cli", "--", "strona-lokalna", "--kopia"]
    )
    assert opcje == ["--przegladarka"]
    assert program == ("python", "-m", "eliczydlo.wejscie_cli")
    assert argumenty == ("strona-lokalna", "--kopia")


def test_ramka_bez_dwoch_separatorow_to_blad_wywolania() -> None:
    with pytest.raises(ValueError):
        ramka._rozbij_polecenie(["--", "tylko-program"])
