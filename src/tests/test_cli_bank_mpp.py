"""Wiring wiersza poleceń dla rozstrzygnięcia zapłaty poza MPP i decyzji o zakupie sprzed utraty zwolnienia.

Ścieżka: `main()` -> polecenia banku i podatków -> `klienci.polecenia` -> `uslugi.bank` / `uslugi.zwolnienie_vat`.
Baza jest pusta, więc każde polecenie z id 999 dotyczy czegoś, czego nie ma: wtedy kod wyjścia to 1 i nic się nie
zapisuje. Lista zakupów za rok bez zakupów to jedyne polecenie z kodem 0 i konkretnym zdaniem."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy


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


def test_cli_mpp_rozstrzygnij_bez_zaplaty_odmawia(plik_config: Path):
    """`bank mpp-rozstrzygnij` z id zapłaty i faktury, których nie ma, odmawia kodem 1. Przed dodaniem polecenia
    argparse zwraca 2 (nieznane polecenie), więc asercja na 1 pada."""
    assert main([
        "--config", str(plik_config), "bank", "mpp-rozstrzygnij",
        "--pozycja", "999", "--faktura", "999", "--rodzaj", "koszt_skorygowany", "--data", "2027-01-10",
    ]) == 1


def test_cli_mpp_cofnij_bez_rozstrzygniecia_odmawia(plik_config: Path):
    """`bank mpp-cofnij` bez rozstrzygnięcia do cofnięcia odmawia kodem 1 i niczego nie zdejmuje."""
    assert main([
        "--config", str(plik_config), "bank", "mpp-cofnij",
        "--pozycja", "999", "--faktura", "999", "--rodzaj", "dostawca_rozliczyl_vat",
    ]) == 1


def test_cli_zwiazek_nie_odliczam_bez_zakupu_odmawia(plik_config: Path):
    """`podatki zwiazek-zakupu nie-odliczam` dla zakupu, którego nie ma, odmawia kodem 1."""
    assert main([
        "--config", str(plik_config), "podatki", "zwiazek-zakupu", "nie-odliczam", "--faktura-zakupu", "999",
    ]) == 1


def test_cli_zwiazek_lista_bez_zakupow_mowi_wprost(plik_config: Path, capsys):
    """`podatki zwiazek-zakupu lista` za rok bez zakupów sprzed utraty drukuje to zdanie i kończy się kodem 0."""
    assert main(["--config", str(plik_config), "podatki", "zwiazek-zakupu", "lista", "--rok", "2026"]) == 0
    assert "Brak zakupów sprzed utraty zwolnienia w 2026 r." in capsys.readouterr().out
