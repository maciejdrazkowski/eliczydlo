"""Tabela wyboru programu: po jednym testie na wiersz i kolejność źródeł configu.

Dane są fikcyjne. Rejestr i `okno.toml` leżą w katalogu tymczasowym, a środowisko podaje się jawnie,
więc test nie czyta ani nie zmienia prawdziwego rejestru.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from eliczydlo.okno.wybor import Program, WyborProgramu, wybierz

FIRMA_A = "1234563218"
FIRMA_B = "1122004005"


@pytest.fixture
def stan(tmp_path: Path) -> Path:
    return tmp_path / "stan"


@pytest.fixture
def srodowisko(tmp_path: Path) -> dict[str, str]:
    return {"APPDATA": str(tmp_path / "appdata")}


def _firma(tmp_path: Path, nazwa: str, *, nip: str = FIRMA_A, zdalny: bool = False) -> Path:
    katalog = tmp_path / "firmy" / nazwa
    katalog.mkdir(parents=True, exist_ok=True)
    linie = [
        "[firma]",
        f'nip = "{nip}"',
        'nazwa = "Firma Przykładowa"',
        "",
        "[sciezki]",
        'baza_danych = "ksiegi.sqlite"',
    ]
    if zdalny:
        linie += [
            "",
            "[zdalny]",
            'ssh = "/usr/bin/ssh"',
            'host = "eliczydlo-okno"',
            'polecenie = "eliczydlo zdalnie"',
            'katalog_kopii = "kopie"',
        ]
    config = katalog / "config.toml"
    config.write_text("\n".join(linie) + "\n", encoding="utf-8")
    return config


def _katalog_danych(tmp_path: Path) -> Path:
    katalog = tmp_path / "appdata" / "eliczydlo"
    katalog.mkdir(parents=True, exist_ok=True)
    return katalog


def _rejestr(tmp_path: Path, wpisy: tuple[tuple[str, Path], ...]) -> None:
    bloki = [
        f'[[podmiot]]\nentity_id = "{nip}"\nnazwa = "Firma Przykładowa"\nconfig = {json.dumps(str(config))}\n'
        for nip, config in wpisy
    ]
    (_katalog_danych(tmp_path) / "podmioty.toml").write_text("\n".join(bloki), encoding="utf-8")


def _okno(tmp_path: Path, tekst: str) -> None:
    (_katalog_danych(tmp_path) / "okno.toml").write_text(tekst, encoding="utf-8")


def _stara_baza(config: Path) -> None:
    (config.parent / "ksiegi.sqlite").write_bytes(b"")


def _nowa_baza(config: Path) -> None:
    (config.parent / "eliczydlo.ksiegi.sqlite").write_bytes(b"")


def _znacznik_przelaczono(config: Path) -> None:
    (config.parent / "eliczydlo.ksiegi.znacznik.json").write_text(
        json.dumps({"stan": "przelaczono"}), encoding="utf-8"
    )


def test_wiersz_1_flaga_nowe_ksiegi_daje_ekran_ksiag(srodowisko: dict[str, str], stan: Path) -> None:
    assert wybierz(("--nowe-ksiegi",), srodowisko, stan) == WyborProgramu(Program.NOWY, None, nowe_ksiegi=True)


def test_wiersz_1_wynik_ksiag_daje_ekran_ksiag(srodowisko: dict[str, str], stan: Path) -> None:
    stan.mkdir()
    (stan / "wynik-ksiag.json").write_text("{}", encoding="utf-8")
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, nowe_ksiegi=True)


def test_wiersz_1_zlecenie_ksiag_daje_ekran_ksiag(srodowisko: dict[str, str], stan: Path) -> None:
    stan.mkdir()
    (stan / "zlecenie-ksiag.json").write_text("{}", encoding="utf-8")
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, nowe_ksiegi=True)


def test_wiersz_2_serwer_w_oknie_toml_daje_nowy_program(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    config = _firma(tmp_path, "a", zdalny=True)
    _stara_baza(config)
    _okno(tmp_path, '[okno]\ntryb = "serwer"\nadres = "https://ksiegi.example"\n')
    # Serwer wygrywa z `[zdalny]` i ze starą bazą, bo to wiersz wyżej w tabeli
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.NOWY, config, False)


def test_wiersz_3_brakujacy_config_z_argumentu_daje_pierwsze_uruchomienie(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    firma = _firma(tmp_path, "a")
    _rejestr(tmp_path, ((FIRMA_A, firma),))
    brak = tmp_path / "nie-ma" / "config.toml"
    # Wskazany plik, którego nie ma, nie wraca do pierwszej firmy z rejestru: start idzie jak pierwsze uruchomienie.
    assert wybierz(("--config", str(brak)), srodowisko, stan) == WyborProgramu(Program.NOWY, None, False)


def test_wiersz_3_brakujacy_config_ze_srodowiska_daje_pierwsze_uruchomienie(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    brak = tmp_path / "nie-ma" / "config.toml"
    srodowisko["ELICZYDLO_CONFIG"] = str(brak)
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, False)


def test_wiersz_4_zniknal_config_ostatniej_firmy_daje_liste(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    config = _firma(tmp_path, "a")
    _rejestr(tmp_path, ((FIRMA_A, config),))
    _okno(tmp_path, f'[okno]\ntryb = "lokalny"\nostatnia = "{FIRMA_A}"\n')
    config.unlink()
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, False)


def test_wiersz_4_ostatnia_firma_spoza_rejestru_nie_oddaje_pierwszej(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    config_b = _firma(tmp_path, "b", nip=FIRMA_B)
    _rejestr(tmp_path, ((FIRMA_B, config_b),))
    _okno(tmp_path, f'[okno]\ntryb = "lokalny"\nostatnia = "{FIRMA_A}"\n')
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, False)


def test_wiersz_5_bez_ostatniej_i_bez_rejestru_daje_pierwsze_uruchomienie(
    srodowisko: dict[str, str], stan: Path
) -> None:
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, False)


def test_wiersz_6_zdalny_w_configu_daje_stary_program(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    config = _firma(tmp_path, "a", zdalny=True)
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.STARY, config, False)


def test_wiersz_7_stara_baza_daje_stary_program(tmp_path: Path, srodowisko: dict[str, str], stan: Path) -> None:
    config = _firma(tmp_path, "a")
    _stara_baza(config)
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.STARY, config, False)


def _przygotuj_nowa(config: Path) -> None:
    _stara_baza(config)
    _nowa_baza(config)


def _przygotuj_brak(config: Path) -> None:
    """Bez żadnej bazy: firma jest w configu, ale księgi nigdzie jeszcze nie leżą."""


@pytest.mark.parametrize(
    "przygotuj",
    [
        pytest.param(_przygotuj_nowa, id="nowa"),
        pytest.param(_znacznik_przelaczono, id="zagubiona"),
        pytest.param(_przygotuj_brak, id="brak"),
    ],
)
def test_wiersz_8_nowa_zagubiona_albo_brak_daje_nowy_program(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path, przygotuj: Callable[[Path], None]
) -> None:
    config = _firma(tmp_path, "a")
    przygotuj(config)
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.NOWY, config, False)


def test_argument_config_ma_pierwszenstwo_przed_zmienna(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    argument = _firma(tmp_path, "a", zdalny=True)
    srodowisko["ELICZYDLO_CONFIG"] = str(tmp_path / "nie-ma" / "config.toml")
    assert wybierz(("--config", str(argument)), srodowisko, stan) == WyborProgramu(Program.STARY, argument, False)


def test_zmienna_config_ma_pierwszenstwo_przed_ostatnia_firma(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    zmienna = _firma(tmp_path, "a", zdalny=True)
    ostatnia = _firma(tmp_path, "b", nip=FIRMA_B, zdalny=True)
    _rejestr(tmp_path, ((FIRMA_B, ostatnia),))
    _okno(tmp_path, f'[okno]\ntryb = "lokalny"\nostatnia = "{FIRMA_B}"\n')
    srodowisko["ELICZYDLO_CONFIG"] = str(zmienna)
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.STARY, zmienna, False)


def test_ostatnia_firma_ma_pierwszenstwo_przed_pierwsza_z_rejestru(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    pierwsza = _firma(tmp_path, "a", zdalny=True)
    ostatnia = _firma(tmp_path, "b", nip=FIRMA_B, zdalny=True)
    _rejestr(tmp_path, ((FIRMA_A, pierwsza), (FIRMA_B, ostatnia)))
    _okno(tmp_path, f'[okno]\ntryb = "lokalny"\nostatnia = "{FIRMA_B}"\n')
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.STARY, ostatnia, False)


def test_pierwsza_z_rejestru_gdy_brak_ostatniej(tmp_path: Path, srodowisko: dict[str, str], stan: Path) -> None:
    pierwsza = _firma(tmp_path, "a", zdalny=True)
    druga = _firma(tmp_path, "b", nip=FIRMA_B, zdalny=True)
    _rejestr(tmp_path, ((FIRMA_A, pierwsza), (FIRMA_B, druga)))
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.STARY, pierwsza, False)


def test_wiersz_1_wynik_ksiag_dla_firmy_stara_daje_ekran_wyniku(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    config = _firma(tmp_path, "a")
    _stara_baza(config)
    stan.mkdir()
    (stan / "wynik-ksiag.json").write_text("{}", encoding="utf-8")
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.NOWY, config, nowe_ksiegi=True)


def test_po_cofnij_ikona_wraca_do_dotychczasowego_programu(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    config = _firma(tmp_path, "a")
    _nowa_baza(config)
    _stara_baza(config)
    _znacznik_przelaczono(config)
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.NOWY, config, False)
    # Cofnięcie odsuwa nowy plik z nazwy i zostawia znacznik `cofnieto`, czyli stan STARA.
    (config.parent / "eliczydlo.ksiegi.sqlite").rename(config.parent / "eliczydlo.ksiegi-cofnieta.sqlite")
    (config.parent / "eliczydlo.ksiegi.znacznik.json").write_text(json.dumps({"stan": "cofnieto"}), encoding="utf-8")
    assert wybierz(("--config", str(config)), srodowisko, stan) == WyborProgramu(Program.STARY, config, False)


def test_wybor_nie_importuje_gui() -> None:
    # Wybór działa przed programem, więc sprawdzamy to w świeżym interpreterze, a nie w pamięci pytest.
    kod = "import sys; import eliczydlo.okno.wybor; sys.exit(1 if 'eliczydlo.gui' in sys.modules else 0)"
    srodowisko = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
    wynik = subprocess.run([sys.executable, "-c", kod], env=srodowisko, capture_output=True, text=True, check=False)
    assert wynik.returncode == 0, wynik.stderr
