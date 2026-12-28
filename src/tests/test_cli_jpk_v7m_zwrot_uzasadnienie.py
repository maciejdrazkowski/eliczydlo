"""`jpk v7m --zwrot` i `--uzasadnienie` z wiersza poleceń trafiają do tej samej
funkcji co okno i strona (`klienci.polecenia.generuj_jpk_v7m`).

Generację podmieniamy na atrapę, która zapisuje argumenty: sprawdzamy, co CLI
przekazało do usługi, a nie to, co usługa zrobiła z plikiem (to pokrywają testy
`jpk_v7m` i `korekta_uzasadnienie`).
"""

from __future__ import annotations

import shlex
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.__main__ import main
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi.jpk import PodgladV7
from tests.conftest import NIP_TESTOWY, kontekst_testowy


@pytest.fixture
def jdg(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa JDG",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="jdg",
    )
    return wynik.plik_config


def test_zwrot_i_uzasadnienie_z_cli_ida_do_generacji_v7m(jdg, monkeypatch, capsys):
    wolania: list[dict] = []

    def atrapa(cfg, conn, okres, **kwargs):
        wolania.append({"okres": okres, **kwargs})
        dane = SimpleNamespace(
            p_38_podatek_nalezny=0,
            p_48_podatek_naliczony=0,
            p_51_do_zaplaty=0,
            p_53_nadwyzka_naliczonego=0,
            zwrot_termin=kwargs["zwrot_termin"],
            p_54_zwrot=None,
            p_62_do_przeniesienia=0,
            odmowy_pozycji=(),
            uwagi_pozycji=(),
        )
        return SimpleNamespace(okres=okres, sciezka_xml=Path("JPK_V7M.xml"), dane=dane)

    monkeypatch.setattr(polecenia, "generuj_jpk_v7m", atrapa)
    # Atrapa nie zapisuje pliku, więc wydruk skrótu dostaje stały skrót: ten test dotyczy zwrotu i uzasadnienia.
    monkeypatch.setattr(uslugi_jpk, "skrot_wygenerowanego", lambda conn, okres, *, rodzaj: "0" * 64)

    assert main(
        [
            "--config",
            str(jdg),
            "jpk",
            "v7m",
            "--okres",
            "2026-10",
            "--zwrot",
            "vat-25",
            "--uzasadnienie",
            "Zawyżony podatek naliczony",
        ]
    ) == 0

    [wolanie] = wolania
    assert wolanie["okres"] == "2026-10"
    assert wolanie["zwrot_termin"] == "vat-25"
    assert wolanie["uzasadnienie"] == "Zawyżony podatek naliczony"


def _podglad(rodzaj: str, uzasadnienie: str | None, okres: str = "2026-10") -> PodgladV7:
    return PodgladV7(
        okres=okres,
        rodzaj=rodzaj,
        data_wytworzenia="2026-11-05T10:00:00+01:00",
        sha256="ab" * 32,
        cel_zlozenia=2,
        p_38=Decimal("230"),
        p_48=Decimal("0"),
        p_51=Decimal("230"),
        p_53=Decimal("0"),
        zwrot_termin="vat-25",
        uzasadnienie=uzasadnienie,
        uwagi=(),
    )


def test_podglad_v7m_z_cli_nic_nie_zapisuje_i_podaje_polecenie_zapisu(jdg, monkeypatch, capsys):
    """`jpk v7m --podglad` drukuje kwoty, datę i skrót i nic nie zapisuje. Wiersz zapisu niesie te same wartości,
    a uzasadnienie jest w cudzysłowie powłoki, więc da się je wkleić bez zmian."""
    uzasadnienie = 'Zawyżony "podatek" naliczony'
    monkeypatch.setattr(uslugi_jpk, "przygotuj_v7m", lambda *a, **k: _podglad("JPK_V7M", uzasadnienie))
    zapisy: list[dict] = []
    monkeypatch.setattr(polecenia, "generuj_jpk_v7m", lambda *a, **k: zapisy.append(k))

    argv = ["--config", str(jdg), "jpk", "v7m", "--okres", "2026-10", "--zwrot", "vat-25", "--uzasadnienie", uzasadnienie]
    assert main([*argv, "--podglad"]) == 0

    wyjscie = capsys.readouterr().out
    assert zapisy == []
    assert "P_38 (podatek należny): 230" in wyjscie
    linia = next(w for w in wyjscie.splitlines() if w.startswith("Zapis tego pliku: "))
    tokeny = shlex.split(linia.removeprefix("Zapis tego pliku: "))
    assert tokeny[tokeny.index("--uzasadnienie") + 1] == uzasadnienie
    assert tokeny[tokeny.index("--zwrot") + 1] == "vat-25"
    assert tokeny[tokeny.index("--data-wytworzenia") + 1] == "2026-11-05T10:00:00+01:00"
    assert tokeny[tokeny.index("--oczekiwany-sha256") + 1] == "ab" * 32


def test_podglad_v7k_z_cli_nic_nie_zapisuje_i_podaje_polecenie_zapisu(jdg, monkeypatch, capsys):
    monkeypatch.setattr(uslugi_jpk, "przygotuj_v7k", lambda *a, **k: _podglad("JPK_V7K", None, "2026-12"))

    assert main(["--config", str(jdg), "jpk", "v7k", "--okres", "2026-12", "--podglad"]) == 0

    wyjscie = capsys.readouterr().out
    assert "Podgląd JPK_V7K za 2026-12" in wyjscie
    linia = next(w for w in wyjscie.splitlines() if w.startswith("Zapis tego pliku: "))
    assert linia.startswith("Zapis tego pliku: jpk v7k --okres 2026-12")


def test_zapis_v7m_z_cli_bez_skrotu_odmawia_komunikatem(jdg, capsys):
    """Data wytworzenia bez skrótu z podglądu nie zapisuje pliku. CLI odmawia komunikatem, bez śladu stosu."""
    assert main(
        ["--config", str(jdg), "jpk", "v7m", "--okres", "2026-10", "--data-wytworzenia", "2026-11-05T10:00:00+01:00"]
    ) == 1
    assert "razem z SHA-256 z podglądu" in capsys.readouterr().out


def test_zapis_v7k_z_cli_bez_skrotu_odmawia_komunikatem(jdg, capsys):
    """Data wytworzenia bez skrótu z podglądu nie zapisuje JPK_V7K, tak jak przy V7M. CLI odmawia komunikatem."""
    assert main(
        ["--config", str(jdg), "jpk", "v7k", "--okres", "2026-12", "--data-wytworzenia", "2027-01-10T10:00:00+01:00"]
    ) == 1
    assert "razem z SHA-256 z podglądu" in capsys.readouterr().out


def test_zapis_v7k_z_cli_zla_data_nie_pada_sladem_stosu(jdg, capsys):
    assert main(
        [
            "--config",
            str(jdg),
            "jpk",
            "v7k",
            "--okres",
            "2026-12",
            "--data-wytworzenia",
            "2027-13-45",
            "--oczekiwany-sha256",
            "ab" * 32,
        ]
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out
