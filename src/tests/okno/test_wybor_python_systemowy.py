"""Środowisko okna z innego wydania Pythona po aktualizacji Linuksa: wybór na nim nie wstaje i pokazuje polecenie.

Dane są fikcyjne. Wersje Pythona podaje się jawnie, a `/usr/bin/python3` nie jest uruchamiany w teście.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.okno import wybor
from eliczydlo.okno.wybor import Program, WyborProgramu


@pytest.fixture
def okno(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Układ `<W>/venv/bin/python` z `<W>/okno` zbudowanym z Pythona 3.12.3."""
    w = tmp_path / "biezace"
    (w / "venv" / "bin").mkdir(parents=True)
    (w / "okno" / "bin").mkdir(parents=True)
    (w / "venv" / "bin" / "python").write_text("", encoding="utf-8")
    (w / "okno" / "bin" / "python").write_text("", encoding="utf-8")
    (w / "okno" / "pyvenv.cfg").write_text("home = /usr/bin\nversion = 3.12.3\n", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(w / "venv" / "bin" / "python"))
    monkeypatch.setattr(sys, "platform", "linux")
    return w / "okno"


def test_to_samo_wydanie_daje_interpreter_okna(okno: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Poprawka 3.12.9 nie zmienia środowiska, więc porównujemy wydanie X.Y.
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: "3.12.9")
    assert wybor._polecenie_ramki() == (str(okno / "bin" / "python"), str(wybor._RAMKA))


def test_inne_wydanie_nie_daje_interpretera_okna(okno: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: "3.14.1")
    assert wybor._polecenie_ramki() is None


def test_brak_wersji_systemowej_nie_daje_dowodu_zgodnosci(okno: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: None)
    assert wybor._polecenie_ramki() is None


def test_brak_pyvenv_cfg_nie_daje_dowodu_zgodnosci(okno: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (okno / "pyvenv.cfg").unlink()
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: "3.12.3")
    assert wybor._polecenie_ramki() is None


def test_wersja_systemowa_bez_pythona_to_brak_wersji(monkeypatch: pytest.MonkeyPatch) -> None:
    def brak_programu(*_argumenty: object, **_opcje: object) -> None:
        raise FileNotFoundError(wybor.PYTHON_SYSTEMOWY)

    monkeypatch.setattr(wybor.subprocess, "run", brak_programu)
    assert wybor._wersja_systemowa() is None


def test_wersja_systemowa_bierze_wynik_interpretera_systemowego(monkeypatch: pytest.MonkeyPatch) -> None:
    polecenia: list[list[str]] = []

    def uruchom(argumenty: list[str], **_opcje: object) -> SimpleNamespace:
        polecenia.append(argumenty)
        return SimpleNamespace(returncode=0, stdout="3.12.3\n")

    monkeypatch.setattr(wybor.subprocess, "run", uruchom)
    assert wybor._wersja_systemowa() == "3.12.3"
    assert polecenia[0][0] == wybor.PYTHON_SYSTEMOWY


def test_wersja_pyvenv_czyta_klucz_version_a_nie_version_info(tmp_path: Path) -> None:
    plik = tmp_path / "pyvenv.cfg"
    plik.write_text("version_info = 3.14.1\nversion = 3.12.3\n", encoding="utf-8")
    assert wybor._wersja_pyvenv(plik) == "3.12.3"


def test_inne_wydanie_otwiera_przegladarke_i_podaje_polecenie_instalacji(
    okno: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: "3.14.1")
    zgloszone: list[tuple[int, str]] = []
    monkeypatch.setattr(wybor.ramka, "zglos_blad_okna", lambda kod, tresc: zgloszone.append((kod, tresc)))
    uruchomienia: list[tuple[str, ...]] = []

    def uruchom(argumenty: tuple[str, ...], **_opcje: object) -> SimpleNamespace:
        uruchomienia.append(argumenty)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(wybor.subprocess, "run", uruchom)
    wynik = wybor._uruchom_ramke(WyborProgramu(Program.NOWY, None, nowe_ksiegi=False), (), kopia=False)

    assert wynik == 0
    assert uruchomienia == [
        (
            sys.executable,
            str(wybor._RAMKA),
            "--przegladarka",
            "--",
            sys.executable,
            "-m",
            "eliczydlo.wejscie_cli",
            "--",
            "strona-lokalna",
        )
    ]
    assert len(zgloszone) == 1
    assert zgloszone[0][0] == wybor.ramka.KOD_BRAK_OKNA
    assert wybor.POLECENIE_INSTALACJI in zgloszone[0][1]


def test_brak_srodowiska_okna_nie_zglasza_niezgodnosci(okno: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Bez `okno/bin/python` nie ma czego odtwarzać w komunikacie, więc cisza jest poprawna.
    (okno / "bin" / "python").unlink()
    monkeypatch.setattr(wybor, "_wersja_systemowa", lambda: "3.14.1")
    zgloszone: list[tuple[int, str]] = []
    monkeypatch.setattr(wybor.ramka, "zglos_blad_okna", lambda kod, tresc: zgloszone.append((kod, tresc)))
    monkeypatch.setattr(wybor.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))

    wybor._uruchom_ramke(WyborProgramu(Program.NOWY, None, nowe_ksiegi=False), (), kopia=False)

    assert zgloszone == []


def test_polecenie_instalacji_wskazuje_skrypt_w_drzewie() -> None:
    # Komunikat podaje polecenie do wpisania w katalogu paczki albo checkoutu. Po przejściu na katalogi wydań
    # `instaluj.sh` zostaje w tym miejscu, więc stała musi wskazywać istniejący plik, a nie tylko pasować tekstem.
    repo = Path(__file__).resolve().parents[3]
    polecenie = wybor.POLECENIE_INSTALACJI.split()
    assert polecenie[:2] == ["bash", "src/packaging/linux/instaluj.sh"]
    assert (repo / polecenie[1]).is_file()
