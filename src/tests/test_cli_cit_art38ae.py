"""CLI `cit art38ae`: odpowiedź o działalności i kurs NBP do progu z art. 38ae.

Te same funkcje co okno i strona (reguła 4). Kurs idzie z atrapy NBP, bez sieci.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as konfiguracja
from eliczydlo.core import db
from eliczydlo.kursy import nbp
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import kontekst_testowy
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
    # Okres 1 kończy się 31.12.2027 (piątek), dniem roboczym, więc kurs jest z tego dnia. Ten przypadek nie odróżnia
    # dnia roboczego od końca okresu: robi to test z okresem kończącym się w weekend, niżej.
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


@pytest.mark.parametrize(
    ("rok", "dzien_kursu"),
    [
        # 31.12.2028 to niedziela: 1.01.2028 był sobotą, rok ma 366 dni, 365 = 52 × 7 + 1, kurs z piątku 29.12.2028.
        (2028, date(2028, 12, 29)),
        # 31.12.2033 to sobota: 1.01.2033 był sobotą, rok ma 365 dni, 364 = 52 × 7, kurs z piątku 30.12.2033.
        (2033, date(2033, 12, 30)),
    ],
)
def test_cli_kurs_art38ae_roku_konczacego_sie_w_weekend_pyta_o_dzien_roboczy(
    spolka: Path, monkeypatch, capsys, rok: int, dzien_kursu: date
) -> None:
    """Okres kończy się w sobotę albo niedzielę, a tabela NBP tego dnia nie istnieje, więc program ma zapytać
    o ostatni dzień roboczy, nie o koniec okresu. Regresja `dzien = okres.data_do` wysłałaby do NBP dzień wolny
    i ten test by ją złapał: atrapa dostaje dokładnie jedno zapytanie o `dzien_kursu`."""
    cfg = konfiguracja.wczytaj(sciezka_config=spolka)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        # Okresy przylegają bez luki, a scena ma otwarty 2027, więc otwiera się każdy rok do badanego.
        for kolejny in range(2028, rok + 1):
            okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
                conn,
                kontekst=kontekst_testowy("przygotowanie ksiąg"),
                nazwa=str(kolejny),
                data_od=date(kolejny, 1, 1),
                data_do=date(kolejny, 12, 31),
            )
    finally:
        conn.close()
    zapytane: list[date] = []

    def kurs(waluta, dzien, client=None):
        zapytane.append(dzien)
        return nbp.WynikKursu(
            waluta=waluta,
            na_dzien=dzien,
            kurs=Decimal("4.2000"),
            tabela=f"250/A/NBP/{rok}",
            data_publikacji=dzien,
        )

    monkeypatch.setattr(nbp, "kurs_dnia", kurs)
    assert main(["--config", str(spolka), "cit", "art38ae", "kurs", "--okres", str(okres_id)]) == 0
    assert zapytane == [dzien_kursu]
    assert f"z dnia {dzien_kursu.isoformat()}" in capsys.readouterr().out
