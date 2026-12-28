"""`jpk v7m --zwrot` i `--uzasadnienie` z wiersza poleceń trafiają do tej samej
funkcji co okno i strona (`klienci.polecenia.generuj_jpk_v7m`).

Generację podmieniamy na atrapę, która zapisuje argumenty: sprawdzamy, co CLI
przekazało do usługi, a nie to, co usługa zrobiła z plikiem (to pokrywają testy
`jpk_v7m` i `korekta_uzasadnienie`).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.__main__ import main
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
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
