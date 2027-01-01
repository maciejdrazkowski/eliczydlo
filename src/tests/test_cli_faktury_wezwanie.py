"""`faktury wezwanie` i `faktury wezwanie-wystaw` z wiersza poleceń: odmowa
domeny wychodzi komunikatem `BŁĄD:` i kodem 1, nie tracebackiem.

Przed tą zmianą krotka wyjątków obu poleceń łapała tylko `FakturyError`
i `NieprawidloweDaneError`. `PodatkiError` (brak stawki odsetek w rejestrze)
i zwykły `ValueError` z odtworzenia XML przechodziły przez `main` jako
traceback. Faktury tu nie zasiewamy: `faktura_po_numerze` i samą domenę
zastępuje atrapa rzucająca prawdziwy wyjątek, więc test dowodzi wyłącznie
tego, co polecenie robi z odmową."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import PodatkiError
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import wezwania as uslugi_wezwania
from tests.stare_fikstury import NIP_TESTOWY

_DZIEN = ["--faktura", "FV/2026/1", "--na-dzien", "2026-07-19"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


@pytest.mark.parametrize(
    "argv, funkcja",
    [
        pytest.param(["faktury", "wezwanie", *_DZIEN], "przygotuj", id="wezwanie"),
        pytest.param(["faktury", "wezwanie-wystaw", *_DZIEN], "wystaw", id="wezwanie-wystaw"),
    ],
)
@pytest.mark.parametrize(
    "odmowa",
    [
        pytest.param(
            PodatkiError("Nie ma reguły o kluczu 'odsetki'.", kod="podatki.brak_reguly"),
            id="brak_stawki",
        ),
        pytest.param(ValueError("XML FA(3): plik nie istnieje."), id="brak_pliku_xml"),
    ],
)
def test_odmowa_domeny_to_komunikat_i_kod_1(
    repo, capsys, monkeypatch, argv, funkcja, odmowa
):
    monkeypatch.setattr(uslugi_faktury, "faktura_po_numerze", lambda conn, numer: 1)

    def odrzuc(*args, **kwargs):
        raise odmowa

    monkeypatch.setattr(uslugi_wezwania, funkcja, odrzuc)

    assert _uruchom(repo, *argv) == 1
    assert any(
        linia.startswith("BŁĄD: ") for linia in capsys.readouterr().out.splitlines()
    )
