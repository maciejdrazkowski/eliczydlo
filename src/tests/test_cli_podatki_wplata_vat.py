"""`podatki wplata dodaj --rodzaj vat` z wiersza poleceń (parytet z
GUI).

Migracja 0029 dopuściła `rodzaj='vat'` w `wplata.rodzaj`, a
`gui/screens/podatki.py` (przez `gui/polecenia.py`, lista rodzajów z
`dane_ewidencji_wplat`) już umiało zapisać taką wpłatę. `__main__.py`
zostawał jedyną drogą, która ODRZUCAŁA rodzaj 'vat' na poziomie
`argparse` (`choices=["skladka_zdrowotna", "zaliczka_pit"]`), zanim
wpłata w ogóle dotarła do `uslugi.podatki.zapisz_wplate` — który, jak
dowodzi `test_uslugi_podatki_zapisz_wplate_vat.py`, samą wpłatę
przyjmuje bez błędu. Pryncypium repo: CLI pozostaje pełną ścieżką
awaryjną — GUI i CLI mają umieć to samo.

Test jedzie przez `main(argv)`, tą samą drogą co właściciel, wzorem
`test_cli_podatki_profil.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import wplaty
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_wplata_dodaj_rodzaj_vat_przyjmowane_przez_argparse(repo, capsys):
    """Przed naprawą to wywołanie kończyło się `SystemExit(2)` z
    `argparse` — „invalid choice: 'vat'" — zanim `_polecenie_podatki_
    wplata_dodaj` w ogóle dostał sterowanie."""
    kod = _uruchom(
        repo,
        "podatki",
        "wplata",
        "dodaj",
        "--rodzaj",
        "vat",
        "--data",
        "2026-09-25",
        "--okres",
        "2026-08",
        "--kwota",
        "230,00",
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "VAT" in wydruk


def test_wplata_dodaj_rodzaj_vat_zapisuje_wiersz_w_bazie(repo, capsys):
    _uruchom(
        repo,
        "podatki",
        "wplata",
        "dodaj",
        "--rodzaj",
        "vat",
        "--data",
        "2026-09-25",
        "--okres",
        "2026-08",
        "--kwota",
        "230,00",
    )
    capsys.readouterr()

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wpisy = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_VAT)
    finally:
        conn.close()

    assert len(wpisy) == 1
    assert wpisy[0].okres == "2026-08"
    assert wpisy[0].kwota.__str__() == "230.00"


def test_lista_z_filtrem_bez_wynikow_nie_mowi_ze_nic_nie_zaplacono(repo, capsys):
    """Jedna wpłata VAT z 20.05.2026 za kwiecień 2026. Filtr `--rok 2027` nie ma ani jednego wiersza, więc
    wydruk ma nazwać filtr, a nie całą ewidencję. Przed poprawką wydruk brzmi „Ewidencja wpłat jest pusta —
    program przyjmuje, że nic nie zapłacono”, więc asercja o zdaniu o zapłacie pada."""
    _uruchom(
        repo,
        "podatki",
        "wplata",
        "dodaj",
        "--rodzaj",
        "vat",
        "--data",
        "2026-05-20",
        "--okres",
        "2026-04",
        "--kwota",
        "230,00",
    )
    capsys.readouterr()

    kod = _uruchom(repo, "podatki", "wplata", "lista", "--rok", "2027")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "2027" in wydruk
    assert "nic nie zapłacono" not in wydruk
