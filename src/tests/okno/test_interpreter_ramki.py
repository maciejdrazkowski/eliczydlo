"""Interpreter ramki, tryb `--ramka` i kolejność argumentów strony.

Test nie uruchamia procesów. Ścieżki instalacji są w katalogu tymczasowym, a `sys.executable` jest podmieniony.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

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


def test_linux_ramka_idzie_interpreterem_okna_z_instalacji(instalacja: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    okno = instalacja / "okno" / "bin" / "python"
    okno.write_text("", encoding="utf-8")
    (instalacja / "okno" / "pyvenv.cfg").write_text("home = /usr/bin\nversion = 3.12.3\n", encoding="utf-8")
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: "3.12.7")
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


def _nie_sprawdzaj_serwera(_adres: str) -> None:
    raise AssertionError("Kopia nie może sprawdzać adresu serwera.")


def test_kopia_od_polecenia_wyboru_do_strony_lokalnej(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Polecenie ramki powstaje w wyborze, a ramka dostaje je dokładnie tak jak przy starcie. Cel to strona lokalna,
    # mimo że okno.toml ma tryb serwera i adres, który nie odpowiada.
    config = tmp_path / "firma" / "config.toml"
    plik = tmp_path / "okno.toml"
    plik.write_text(
        '[okno]\ntryb = "serwer"\nadres = "https://ksiegi.example"\n'
        '[okno.kopia]\nssh = "/usr/bin/ssh"\nhost = "eliczydlo-okno"\npolecenie = "eliczydlo zdalnie"\n'
        'katalog = "/kopie"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "stan-win"))
    monkeypatch.setattr(ramka, "_plik_okna", lambda: plik)
    monkeypatch.setattr(wybor, "_polecenie_ramki", lambda: (sys.executable, str(wybor._RAMKA)))
    monkeypatch.setattr(wybor, "_program_strony", lambda: (sys.executable, "-m", "eliczydlo.wejscie_cli"))

    polecenia: list[tuple[str, ...]] = []

    def zapisz_polecenie(polecenie: Sequence[str], check: bool = False) -> subprocess.CompletedProcess[bytes]:
        polecenia.append(tuple(polecenie))
        return subprocess.CompletedProcess(args=list(polecenie), returncode=0)

    monkeypatch.setattr(wybor.subprocess, "run", zapisz_polecenie)
    assert wybor._uruchom_ramke(WyborProgramu(Program.NOWY, config, nowe_ksiegi=False), (), kopia=True) == 0
    (polecenie,) = polecenia
    assert polecenie[1] == str(wybor._RAMKA)
    argv = list(polecenie[2:])

    monkeypatch.setattr(ramka, "brak_skladnikow", lambda _platforma: None)
    monkeypatch.setattr(ramka, "otworz_w_dzialajacej", lambda _stan: None)
    monkeypatch.setattr(ramka, "sprawdz_adres", _nie_sprawdzaj_serwera)

    uruchomione: list[ramka.UstawieniaOkna] = []
    pokazane: list[str] = []

    def uruchom(u: ramka.UstawieniaOkna, limit_s: int = 90) -> ramka.Proces:
        uruchomione.append(u)
        return ramka.Proces(
            uchwyt=cast("subprocess.Popen[str]", _StronaLokalna()),
            adres="http://127.0.0.1:43127",
            wejscie="/start?bilet=x",
        )

    def pokaz(adres: str, _wejscie: str, _proces: ramka.Proces | None, _pytac: bool) -> bool:
        pokazane.append(adres)
        return False

    monkeypatch.setattr(ramka, "uruchom_strone", uruchom)
    monkeypatch.setattr(ramka, "_pokaz_okno", pokaz)

    assert ramka.main(argv) == 0
    assert pokazane == ["http://127.0.0.1:43127"]
    (u,) = uruchomione
    assert u.kopia is True
    assert u.argumenty == ("strona-lokalna", "--config", str(config), "--kopia")


class _StronaLokalna:
    """Atrapa procesu strony: nie ma wejścia i kończy się kodem 0."""

    stdin = None

    def wait(self, timeout: float | None = None) -> int:
        return 0


def test_ramka_bez_dwoch_separatorow_to_blad_wywolania() -> None:
    with pytest.raises(ValueError):
        ramka._rozbij_polecenie(["--", "tylko-program"])
