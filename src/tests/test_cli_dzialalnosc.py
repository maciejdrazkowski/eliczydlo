"""Zakończenie działalności z wiersza poleceń: `dzialalnosc zakonczenie|spis|wykaz`.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Sprawdzany jest kod wyjścia
i to, co program wypisuje. Remanent początkowy roku zakończenia wpisuje test wprost przez
`kpir.model`, bo spis na dzień zakończenia bez początku roku odmawia."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

KONIEC_2026 = "2026-12-31"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _wklej_zakonczenie(repo: Path, data: str) -> None:
    """Ręczne wklejenie bloku z wyniku `dzialalnosc zakonczenie` do configu."""
    plik = repo / "config.toml"
    tekst = plik.read_text(encoding="utf-8")
    assert "[dzialalnosc]\n" in tekst
    plik.write_text(tekst.replace("[dzialalnosc]\n", f"[dzialalnosc]\ndata_zakonczenia = {data}\n", 1), encoding="utf-8")


def _zasiej_remanent_poczatkowy(repo: Path, rok: int) -> None:
    conn = db.polacz(repo / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=rok,
        data_spisu=date(rok, 7, 14),
        wartosc=Decimal("0"),
        pozycje=[],
    )
    conn.close()


def test_zakonczenie_wypisuje_blok_do_wklejenia_i_drugi_zapis_to_odmowa(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    wyjscie = capsys.readouterr().out
    assert "[dzialalnosc]\ndata_zakonczenia = 2026-12-31" in wyjscie
    assert "ZWUA" in wyjscie

    _wklej_zakonczenie(repo, KONIEC_2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 1
    assert "już data_zakonczenia" in capsys.readouterr().out


def test_zakonczenie_zle_zapisana_data_to_kod_1(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", "31.12.2026") == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out


def test_spis_bez_daty_zakonczenia_to_odmowa_z_podpowiedzia(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "spis", "--spis-pusty") == 1
    assert "data_zakonczenia" in capsys.readouterr().out


def test_spis_z_pozycjami_liczy_wartosc_i_vat(repo, capsys):
    _zasiej_remanent_poczatkowy(repo, 2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "dzialalnosc",
        "spis",
        "--pozycja",
        "Towar A:1:szt:4000:23:oba",
        "--pozycja",
        "Towar B:2:szt:500:8:oba",
    )

    # 4 000 zł × 23 % = 920 zł; 1 000 zł × 8 % = 80 zł; razem 5 000 zł i 1 000 zł VAT.
    assert kod == 0, capsys.readouterr().out
    wyjscie = capsys.readouterr().out
    assert "2026-12-31" in wyjscie and "5000,00 zł" in wyjscie and "1000,00 zł" in wyjscie


def test_spis_bez_pozycji_i_bez_zgody_to_kod_1(repo, capsys):
    _zasiej_remanent_poczatkowy(repo, 2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "spis") == 1
    assert "zaznacz spis bez towarów" in capsys.readouterr().out


def test_wykaz_bez_daty_to_odmowa_a_z_data_ma_naglowek_csv(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "wykaz") == 1
    capsys.readouterr()

    _zasiej_remanent_poczatkowy(repo, 2026)
    assert _uruchom(repo, "dzialalnosc", "zakonczenie", "--data", KONIEC_2026) == 0
    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "wykaz") == 0
    naglowek = capsys.readouterr().out.splitlines()[0]
    assert naglowek == "lp;nazwa;data_nabycia;wydatki;wartosc_poczatkowa;metoda_amortyzacji;suma_odpisow"


def test_stan_bez_daty_mowi_ze_dzialalnosc_trwa_a_z_data_podaje_skutki(repo, capsys):
    assert _uruchom(repo, "dzialalnosc", "stan") == 0
    assert "Działalność trwa" in capsys.readouterr().out

    _wklej_zakonczenie(repo, KONIEC_2026)
    capsys.readouterr()

    assert _uruchom(repo, "dzialalnosc", "stan") == 0
    wyjscie = capsys.readouterr().out
    assert "kończy się 2026-12-31" in wyjscie
    assert "Spis z natury na dzień 2026-12-31" in wyjscie
