"""CLI `cit art38ae`: odpowiedź o działalności i kurs NBP do progu z art. 38ae.

Te same funkcje co okno i strona (reguła 4). Kurs idzie z atrapy NBP, bez sieci.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as konfiguracja
from eliczydlo.core import db
from eliczydlo.kursy import nbp
from tests.test_cli_cit import _START, spolka  # noqa: F401  (fixtura spółki 2027)


def _liczba_wpisow_kursu(plik_config: Path) -> int:
    cfg = konfiguracja.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        return conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_roku_art38ae'"
        ).fetchone()[0]
    finally:
        conn.close()


def test_cli_odpowiedz_art38ae_zapisuje_i_pokazuje_w_kartotece(spolka: Path, capsys) -> None:
    assert main(["--config", str(spolka), "cit", "profil", "pokaz", "--na-dzien", _START.isoformat()]) == 0
    assert "Działalność z art. 38ae ust. 4 pkt 1: brak odpowiedzi" in capsys.readouterr().out

    assert main([
        "--config", str(spolka), "cit", "art38ae", "odpowiedz", "--profil", "1", "--odpowiedz", "nie",
    ]) == 0
    assert "działalność z art. 38ae ust. 4 pkt 1 to nie" in capsys.readouterr().out

    assert main(["--config", str(spolka), "cit", "profil", "pokaz", "--na-dzien", _START.isoformat()]) == 0
    assert "Działalność z art. 38ae ust. 4 pkt 1: nie" in capsys.readouterr().out


def test_cli_odpowiedz_art38ae_spoza_tak_nie_odrzuca_argparse(spolka: Path) -> None:
    with pytest.raises(SystemExit):
        main([
            "--config", str(spolka), "cit", "art38ae", "odpowiedz", "--profil", "1", "--odpowiedz", "może",
        ])


def test_cli_kurs_art38ae_zapisuje_kurs_z_ostatniego_dnia_roboczego_roku(
    spolka: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(
        nbp,
        "kurs_dnia",
        lambda waluta, dzien, client=None: nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=Decimal("4.2000"),
            tabela="250/A/NBP/2026",
            data_publikacji=dzien,
        ),
    )
    # Kurs zapisuje się na okresie, którego ostatni dzień roboczy wyznacza datę kursu.
    # Okres 1 kończy się 31.12.2027 (czwartek), więc kurs jest z tego dnia.
    assert main(["--config", str(spolka), "cit", "art38ae", "kurs", "--okres", "1"]) == 0
    wyjscie = capsys.readouterr().out
    assert "z dnia 2027-12-31" in wyjscie
    assert "tabela 250/A/NBP/2026" in wyjscie


def test_cli_kurs_art38ae_bez_kursu_nbp_odmawia_i_nic_nie_zapisuje(
    spolka: Path, monkeypatch, capsys
) -> None:
    def brak(waluta, dzien, client=None):
        return nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=None,
            tabela=None,
            data_publikacji=None,
            blad=f"NBP nie ma tabeli na {dzien.isoformat()}",
        )

    monkeypatch.setattr(nbp, "kurs_dnia", brak)
    assert main(["--config", str(spolka), "cit", "art38ae", "kurs", "--okres", "1"]) == 1
    assert "NBP nie ma tabeli na 2027-12-31" in capsys.readouterr().out
    # Bez kursu nic nie trafia do dziennika roku.
    assert _liczba_wpisow_kursu(spolka) == 0
