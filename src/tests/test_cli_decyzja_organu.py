"""`podatki decyzja …` przez `main`: dodaj, lista, zapłać, usuń.

Kwoty i terminy jak w `test_decyzje_organu.py`: 20.03.2027 to sobota, więc rata przypada
na 22.03.2027 (art. 12 § 5 OP). Rata 1 z dokumentu to 2000 zł, a suma rat musi dać 4000 zł.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy


@pytest.fixture
def plik(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu do decyzji"),
        nip=NIP_TESTOWY,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 7, 13),
        forma_prawna="jdg",
    )
    return wynik.plik_config


def _dodaj(plik: Path, *raty: str, kwota: str = "4000") -> int:
    argumenty = [
        "--config", str(plik), "podatki", "decyzja", "dodaj",
        "--zobowiazanie", "doplata-zeznania", "--okres", "2026",
        "--rodzaj", "podatek", "--data-decyzji", "2027-03-01", "--kwota", kwota,
    ]
    for rata in raty:
        argumenty += ["--rata", rata]
    return main(argumenty)


def test_dodaj_zapisuje_raty_i_lista_pokazuje_termin_po_art_12(plik, capsys):
    assert _dodaj(plik, "2027-03-20:2000", "2027-04-20:2000") == 0
    assert "Zapisano decyzję nr 1: 2 rat." in capsys.readouterr().out

    assert main(["--config", str(plik), "podatki", "decyzja", "lista"]) == 0
    wyjscie = capsys.readouterr().out
    assert "rata 1: termin 2027-03-22 (z dokumentu 2027-03-20), kwota 2000 zł, zapłacono 0 zł" in wyjscie


def test_dodaj_z_rata_nie_dajaca_kwoty_jest_odmowa(plik, capsys):
    assert _dodaj(plik, "2027-03-20:2000", "2027-04-20:1999") == 1
    assert "BŁĄD: Raty dają" in capsys.readouterr().out


def test_zaplac_i_usun(plik, capsys):
    assert _dodaj(plik, "2027-03-20:2000", "2027-04-20:2000") == 0
    capsys.readouterr()

    assert main([
        "--config", str(plik), "podatki", "decyzja", "zaplac",
        "--id", "1", "--rata", "1", "--data", "2027-03-21", "--kwota", "2000",
    ]) == 0
    assert "Zapisano wpłatę 2000 zł na ratę 1 decyzji nr 1." in capsys.readouterr().out

    assert main(["--config", str(plik), "podatki", "decyzja", "lista"]) == 0
    assert "zapłacono 2000 zł" in capsys.readouterr().out

    assert main(["--config", str(plik), "podatki", "decyzja", "usun", "--id", "1"]) == 0
    assert "Usunięto decyzję nr 1." in capsys.readouterr().out

    assert main(["--config", str(plik), "podatki", "decyzja", "lista"]) == 0
    assert "Brak decyzji organu w rejestrze." in capsys.readouterr().out
