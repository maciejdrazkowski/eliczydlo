"""Pętla startu w `okno/wybor.py`: kody wyjścia strony, tryb serwera i kopia przy starcie.

Ramka, strona i stary program są atrapami, więc test nie otwiera okna ani nie czyta prawdziwego stanu.
Rejestr, `okno.toml` i stan leżą w katalogu tymczasowym. Dane są fikcyjne.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pytest

from eliczydlo.okno import wybor
from eliczydlo.okno.wybor import Program, WyborProgramu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.kopia import StanKopii, UstawieniaKopii


class _Procesy:
    """Atrapa `subprocess.run`: oddaje kolejne kody wyjścia i pamięta polecenia."""

    def __init__(self, kody: list[int]) -> None:
        self._kody = kody
        self.polecenia: list[tuple[str, ...]] = []

    def __call__(self, polecenie: Sequence[str], check: bool = False) -> subprocess.CompletedProcess[bytes]:
        self.polecenia.append(tuple(polecenie))
        return subprocess.CompletedProcess(args=list(polecenie), returncode=self._kody.pop(0))


@pytest.fixture
def stan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Ustawia katalogi danych i stanu w katalogu tymczasowym. Zwraca katalog stanu okna."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "dane"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "stan-win"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.setenv("HOME", str(tmp_path / "dom"))
    katalog = wybor.katalog_stanu(os.environ, sys.platform)
    katalog.mkdir(parents=True)
    # Rejestr z jedną firmą: bez niego start pyta o config w oknie systemowym (`_trzeba_wskazac_config`).
    dane = tmp_path / "dane" / "eliczydlo"
    dane.mkdir(parents=True)
    firma = tmp_path / "firma" / "config.toml"
    (dane / "podmioty.toml").write_text(
        f'[[podmiot]]\nentity_id = "1122004005"\nnazwa = "Firma Przykładowa"\nconfig = {json.dumps(str(firma))}\n',
        encoding="utf-8",
    )
    return katalog


@pytest.fixture
def komunikaty(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    zebrane: list[str] = []
    monkeypatch.setattr(wybor.ramka, "komunikat_systemowy", lambda _tytul, tresc: zebrane.append(tresc))
    return zebrane


def _procesy(monkeypatch: pytest.MonkeyPatch, kody: list[int]) -> _Procesy:
    atrapa = _Procesy(kody)
    monkeypatch.setattr(wybor.subprocess, "run", atrapa)
    return atrapa


@pytest.fixture(autouse=True)
def interpreter_okna(monkeypatch: pytest.MonkeyPatch) -> tuple[str, ...]:
    """Interpreter okna jako atrapa: test nie zależy od tego, czy na maszynie jest `<W>/okno`."""
    polecenie = ("OKNO-PYTHON", "RAMKA.py")
    monkeypatch.setattr(wybor, "_polecenie_ramki", lambda: polecenie)
    # Program bazowy zależy od systemu (na Windows `eliczydlo.exe`), więc test ustala go jawnie.
    monkeypatch.setattr(wybor, "_program_strony", lambda: (sys.executable, "-m", "eliczydlo.wejscie_cli"))
    return polecenie


def _wybor(monkeypatch: pytest.MonkeyPatch, wynik: WyborProgramu) -> None:
    monkeypatch.setattr(wybor, "wybierz", lambda _argv, _srodowisko, _stan: wynik)


def _zapisz_okno(tmp_path: Path, tresc: str) -> None:
    plik = tmp_path / "dane" / "eliczydlo" / "okno.toml"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_text(tresc, encoding="utf-8")


def _serwer_z_kopia(katalog: Path) -> str:
    # Ścieżkę zapisujemy jak JSON, bo wartość TOML z ukośnikami wstecznymi na Windows się psuje.
    return (
        "[okno]\n"
        'tryb = "serwer"\n'
        'adres = "https://ksiegi.example"\n'
        "[okno.kopia]\n"
        'ssh = "/usr/bin/ssh"\n'
        'host = "eliczydlo-okno"\n'
        'polecenie = "eliczydlo zdalnie"\n'
        f"katalog = {json.dumps(str(katalog))}\n"
    )


def test_katalog_stanu_jak_w_opisie_okna() -> None:
    assert wybor.katalog_stanu({"XDG_STATE_HOME": "/x"}, "linux") == Path("/x") / "eliczydlo"
    assert wybor.katalog_stanu({"HOME": "/dom"}, "linux") == Path("/dom") / ".local" / "state" / "eliczydlo"
    assert wybor.katalog_stanu({"LOCALAPPDATA": "/l"}, "win32") == Path("/l") / "eliczydlo-okno"


def test_kod_0_konczy_start_bez_komunikatu(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 0
    assert len(procesy.polecenia) == 1
    assert komunikaty == []


def test_kod_20_wraca_do_wyboru_i_konczy_drugim_startem(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [20, 0])
    assert wybor.main([]) == 0
    assert len(procesy.polecenia) == 2
    assert komunikaty == []


def test_kod_21_wraca_do_wyboru_i_konczy_drugim_startem(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [21, 0])
    assert wybor.main([]) == 0
    assert len(procesy.polecenia) == 2
    assert komunikaty == []


def test_kod_22_uruchamia_dotychczasowy_program_na_configu_z_dalej_json(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    (stan / "dalej.json").write_text(json.dumps({"config": str(config)}), encoding="utf-8")
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [22, 7])
    assert wybor.main([]) == 7
    assert procesy.polecenia[1] == (sys.executable, "-m", "eliczydlo.gui", "--config", str(config))
    assert komunikaty == []


def test_kod_22_bez_czytelnego_dalej_json_to_blad_programu(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [22])
    assert wybor.main([]) == 1
    assert len(procesy.polecenia) == 1
    assert len(komunikaty) == 1
    assert "dalej.json" in komunikaty[0]


@pytest.mark.parametrize(
    "tresc",
    [
        {"config": "/x/config.toml", "nowe_ksiegi": True},
        {"nowe_ksiegi": False},
        {"inny": "x"},
        {"config": ""},
        ["config"],
    ],
)
def test_dalej_json_ma_dokladnie_jeden_poprawny_klucz(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str], tresc: object
) -> None:
    (stan / "dalej.json").write_text(json.dumps(tresc), encoding="utf-8")
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [22])
    assert wybor.main([]) == 1
    assert len(procesy.polecenia) == 1
    assert "dalej.json" in komunikaty[0]


def test_kod_22_z_nowe_ksiegi_uruchamia_dotychczasowy_program_bez_configu(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    (stan / "dalej.json").write_text(json.dumps({"nowe_ksiegi": True}), encoding="utf-8")
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [22, 0])
    assert wybor.main([]) == 0
    assert procesy.polecenia[1] == (sys.executable, "-m", "eliczydlo.gui")


def test_inny_kod_pokazuje_koniec_logu_i_sciezke(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    linie = [f"linia {n}" for n in range(1, 26)]
    (stan / "strona.log").write_text("\n".join(linie) + "\n", encoding="utf-8")
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [3])
    assert wybor.main([]) == 3
    assert len(procesy.polecenia) == 1
    assert len(komunikaty) == 1
    tekst = komunikaty[0]
    assert "kodem 3" in tekst
    assert str(stan / "strona.log") in tekst
    assert "linia 25" in tekst.splitlines()
    assert "linia 6" in tekst.splitlines()
    assert "linia 5" not in tekst.splitlines()


def test_inny_kod_bez_logu_mowi_ze_log_nie_jest_dostepny(
    stan: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    _procesy(monkeypatch, [5])
    assert wybor.main([]) == 5
    assert "Log strony nie da się odczytać." in komunikaty[0]


def test_ramka_idzie_interpreterem_okna_z_opcjami_program_i_argumentami_strony(
    stan: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    komunikaty: list[str],
    interpreter_okna: tuple[str, ...],
) -> None:
    config = tmp_path / "firma" / "config.toml"
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=True))
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main(["--przegladarka"]) == 0
    # Podpolecenie strony idzie na początku, opcje po nim; program bazowy dostaje zlecenie ksiąg.
    assert procesy.polecenia[0] == (
        *interpreter_okna,
        "--przegladarka",
        "--",
        sys.executable,
        "-m",
        "eliczydlo.wejscie_cli",
        "--",
        "strona-lokalna",
        "--config",
        str(config),
        "--nowe-ksiegi",
    )


def test_bez_okna_na_linuksie_ramka_idzie_w_przegladarce_zwyklym_interpreterem(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    monkeypatch.setattr(wybor, "_polecenie_ramki", lambda: None)
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 0
    assert procesy.polecenia[0][:3] == (sys.executable, str(wybor._RAMKA), "--przegladarka")


def test_stary_program_uruchamia_dotychczasowe_okno_z_configiem(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    _wybor(monkeypatch, WyborProgramu(Program.STARY, config, nowe_ksiegi=False))
    procesy = _procesy(monkeypatch, [9])
    assert wybor.main([]) == 9
    assert procesy.polecenia == [(sys.executable, "-m", "eliczydlo.gui", "--config", str(config))]


def test_tryb_serwera_bez_kopii_idzie_do_ramki(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    _zapisz_okno(tmp_path, '[okno]\ntryb = "serwer"\nadres = "https://ksiegi.example"\n')
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=False))
    pobrano: list[UstawieniaKopii] = []
    monkeypatch.setattr("eliczydlo.strona.kopia.pobierz_kopie", lambda u: pobrano.append(u))
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 0
    assert pobrano == []
    assert procesy.polecenia[0][2:] == (
        "--",
        sys.executable,
        "-m",
        "eliczydlo.wejscie_cli",
        "--",
        "strona-lokalna",
        "--config",
        str(config),
    )


def test_serwer_z_kopia_pobiera_kopie_przed_ramka(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    katalog = tmp_path / "kopie"
    _zapisz_okno(tmp_path, _serwer_z_kopia(katalog))
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=False))
    pobrano: list[UstawieniaKopii] = []
    monkeypatch.setattr("eliczydlo.strona.kopia.pobierz_kopie", lambda u: pobrano.append(u))
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 0
    assert len(pobrano) == 1
    assert pobrano[0].katalog == katalog
    assert pobrano[0].config == config
    assert len(procesy.polecenia) == 1
    assert komunikaty == []


def test_serwer_z_kopia_bez_configu_nie_pobiera_kopii(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    _zapisz_okno(tmp_path, _serwer_z_kopia(tmp_path / "kopie"))
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, None, nowe_ksiegi=False))
    pobrano: list[UstawieniaKopii] = []
    monkeypatch.setattr("eliczydlo.strona.kopia.pobierz_kopie", lambda u: pobrano.append(u))
    _procesy(monkeypatch, [0])
    assert wybor.main([]) == 0
    assert pobrano == []


def test_odmowa_kopii_zatrzymuje_start_i_mowi_co_dalej(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    _zapisz_okno(tmp_path, _serwer_z_kopia(tmp_path / "kopie"))
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=False))

    def nieudane(_u: object) -> None:
        raise Odmowa("strona.kopia_nieudana", "Kopii nie udało się pobrać.", "Spróbuj ponownie.")

    monkeypatch.setattr("eliczydlo.strona.kopia.pobierz_kopie", nieudane)
    monkeypatch.setattr("eliczydlo.strona.kopia.ostatnia_kopia", lambda _katalog: None)
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 1
    assert procesy.polecenia == []
    assert komunikaty == ["Kopii nie udało się pobrać. Spróbuj ponownie.\nNie ma kopii do odczytu."]


def _ostatnia_kopia(katalog: Path) -> StanKopii:
    return StanKopii(
        plik=katalog / "kopia.sqlite",
        pobrano=datetime(2026, 12, 30, 9, 0),
        sha256="0" * 64,
        rozmiar=0,
    )


def test_odmowa_kopii_pyta_o_ostatnia_kopie_z_data_i_nie_otwiera_jej_po_nie(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    katalog = tmp_path / "kopie"
    _zapisz_okno(tmp_path, _serwer_z_kopia(katalog))
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=False))

    def nieudane(_u: object) -> None:
        raise Odmowa("strona.kopia_nieudana", "Serwer nie odpowiada.", "Sprawdź połączenie.")

    pytania: list[str] = []

    def nie(_tytul: str, tresc: str) -> bool:
        pytania.append(tresc)
        return False

    monkeypatch.setattr("eliczydlo.strona.kopia.pobierz_kopie", nieudane)
    monkeypatch.setattr("eliczydlo.strona.kopia.ostatnia_kopia", lambda k: _ostatnia_kopia(k))
    monkeypatch.setattr(wybor.ramka, "zapytaj_systemowo", nie)
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 1
    assert procesy.polecenia == []
    assert komunikaty == []
    assert len(pytania) == 1
    assert "30.12.2026 09:00" in pytania[0]
    assert "tylko do odczytu" in pytania[0]


def test_odmowa_kopii_tak_otwiera_ostatnia_kopie_w_trybie_kopia(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    katalog = tmp_path / "kopie"
    _zapisz_okno(tmp_path, _serwer_z_kopia(katalog))
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=False))

    def nieudane(_u: object) -> None:
        raise Odmowa("strona.kopia_nieudana", "Serwer nie odpowiada.", "Sprawdź połączenie.")

    monkeypatch.setattr("eliczydlo.strona.kopia.pobierz_kopie", nieudane)
    monkeypatch.setattr("eliczydlo.strona.kopia.ostatnia_kopia", lambda k: _ostatnia_kopia(k))
    monkeypatch.setattr(wybor.ramka, "zapytaj_systemowo", lambda _tytul, _tresc: True)
    procesy = _procesy(monkeypatch, [0])
    assert wybor.main([]) == 0
    assert procesy.polecenia[0][-1] == "--kopia"
    assert komunikaty == []


def test_kopia_z_pustym_polem_to_blad_programu(
    stan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, komunikaty: list[str]
) -> None:
    config = tmp_path / "firma" / "config.toml"
    _zapisz_okno(
        tmp_path,
        '[okno]\ntryb = "serwer"\n[okno.kopia]\nssh = "/usr/bin/ssh"\nhost = ""\n'
        'polecenie = "eliczydlo zdalnie"\nkatalog = "/kopie"\n',
    )
    _wybor(monkeypatch, WyborProgramu(Program.NOWY, config, nowe_ksiegi=False))
    _procesy(monkeypatch, [0])
    assert wybor.main([]) == 1
    assert len(komunikaty) == 1
    assert "host" in komunikaty[0]
