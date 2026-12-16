"""Polecenia `korekty-vat` w CLI: odczyty i odmowy na prawdziwym podmiocie JDG.

CLI woła `klienci.polecenia`, tę samą funkcję co okno i strona, więc odmowa z usługi
wychodzi tu jako `ODMOWA` z kodem wyjścia 1, a odczyt jako zdanie o stanie bazy.
Dowody: kod wyjścia i wiersze czytane SELECT-em, nie sam komunikat.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa JDG",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    return wynik.plik_config


def _korekty(plik: Path, *argv: str) -> int:
    return main(["--config", str(plik), "korekty-vat", *argv])


def test_proporcja_bez_obrotu_w_roku_poprzednim_to_szacunek(jdg, capsys):
    assert _korekty(jdg, "proporcja", "--rok", "2027") == 0

    wyjscie = capsys.readouterr().out
    assert "Proporcja za 2027: szacunkowa (art. 90 ust. 8)" in wyjscie
    assert "Nieodliczony VAT z zakupów roku 2027: 0 zł." in wyjscie


def test_vat26_bez_pojazdow_mowi_wprost(jdg, capsys):
    assert _korekty(jdg, "vat26") == 0

    assert "Brak wpisanych pojazdów: nie ma terminów VAT-26." in capsys.readouterr().out


def test_pojazd_na_nieistniejacym_zakupie_to_odmowa_kod_1(jdg, capsys):
    assert _korekty(jdg, "pojazd", "--faktura-zakup", "999", "--udzial", "50") == 1

    assert "ODMOWA" in capsys.readouterr().out


def test_ulga_na_nieistniejacej_fakturze_to_odmowa_kod_1(jdg, capsys):
    assert _korekty(jdg, "ulga-zle-dlugi", "--faktura-sprzedaz", "999") == 1

    assert "ODMOWA" in capsys.readouterr().out


def test_zmiana_z_zla_data_to_odmowa_przed_zapisem(jdg, capsys):
    assert _korekty(
        jdg, "zmiana-przeznaczenia", "--faktura-zakup", "999", "--od", "2027-13-01", "--prawo", "pelne"
    ) == 1

    assert "ODMOWA" in capsys.readouterr().out
