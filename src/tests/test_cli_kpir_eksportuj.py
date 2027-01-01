"""`kpir eksportuj {srodki-trwale|remanenty|zamkniecia}` z wiersza poleceń.

Trzy eksporty audytowe istniały wyłącznie jako funkcje domenowe
(`kpir.eksport.eksportuj_srodki_trwale/_remanenty/_zamkniecia`) —
regenerowane jako SKUTEK UBOCZNY mutacji przez
`uslugi.eksport.eksportuj_po_zmianie`, ale bez żadnej drogi, którą
właściciel mógłby je odtworzyć NA ŻĄDANIE: zero wywołań w `gui/` i zero
w `__main__.py`. Eksport audytowy jest tym, co trafia do kontroli
skarbowej — plik zgubiony albo uszkodzony musiał dotąd czekać na
przypadkową kolejną mutację księgi, żeby się odtworzyć.

`uslugi.kpir.eksportuj_srodki_trwale/_remanenty/_zamkniecia(cfg, conn)`
są re-eksportem czystym: bez `kontekst`, bez wpisu w dzienniku — wzorem
`uslugi.bank.eksportuj_wyciagi`, bo to zdeterminowane odtworzenie pliku
z już zaksięgowanego stanu, nie nowe zdarzenie księgowe. Zwracają
`None`, gdy odpowiadająca tabela jest pusta, żeby CLI nie napisało
pustego pliku CSV, który wyglądałby dla kontroli jak potwierdzenie
„firma nie ma nic do pokazania" zamiast „program nie ma czego
eksportować".

Testy jadą przez `main(argv)`, tą samą drogą co właściciel."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY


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
        # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _liczba_wpisow_dziennika(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        row = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()
        return int(row[0])
    finally:
        conn.close()


def _wiersze_csv(sciezka: Path) -> list[dict[str, str]]:
    with sciezka.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# --- srodki-trwale ---


def test_srodki_trwale_pusta_baza_odmawia_i_nie_pisze_pliku(repo, capsys):
    assert _uruchom(repo, "kpir", "eksportuj", "srodki-trwale") == 0
    wyjscie = capsys.readouterr().out
    assert "Brak środków trwałych" in wyjscie
    assert not (repo / "dane" / "eksport" / "srodki-trwale.csv").exists()


def test_srodki_trwale_reeksport_na_zadanie_bez_nowej_mutacji(repo, capsys):
    assert (
        _uruchom(
            repo,
            "kpir",
            "srodek-trwaly",
            "przyjmij",
            "--nazwa",
            "Laptop",
            "--kst",
            "487",
            "--data",
            "2026-08-01",
            "--wartosc",
            "6000",
            "--stawka",
            "0.30",
        )
        == 0
    )
    capsys.readouterr()
    wpisow_przed = _liczba_wpisow_dziennika(repo)

    sciezka = repo / "dane" / "eksport" / "srodki-trwale.csv"
    assert sciezka.exists()
    sciezka.unlink()

    assert _uruchom(repo, "kpir", "eksportuj", "srodki-trwale") == 0
    wyjscie = capsys.readouterr().out
    assert f"eksport: {sciezka}" in wyjscie
    assert sciezka.exists()

    wiersze = _wiersze_csv(sciezka)
    assert [w["nazwa"] for w in wiersze] == ["Laptop"]

    # Re-eksport na żądanie nie jest operacją księgową — nie zostawia
    # nowego wpisu w dzienniku, tak jak `uslugi.bank.eksportuj_wyciagi`.
    assert _liczba_wpisow_dziennika(repo) == wpisow_przed


# --- remanenty ---


def test_remanenty_pusta_baza_odmawia_i_nie_pisze_pliku(repo, capsys):
    assert _uruchom(repo, "kpir", "eksportuj", "remanenty") == 0
    wyjscie = capsys.readouterr().out
    assert "Brak remanentów" in wyjscie
    assert not (repo / "dane" / "eksport" / "remanenty.csv").exists()


def test_remanenty_reeksport_na_zadanie_bez_nowej_mutacji(repo, capsys):
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-07-14", "--wartosc", "0",
            "--spis-pusty"
        )
        == 0
    )
    capsys.readouterr()
    wpisow_przed = _liczba_wpisow_dziennika(repo)

    sciezka = repo / "dane" / "eksport" / "remanenty.csv"
    assert sciezka.exists()
    sciezka.unlink()

    assert _uruchom(repo, "kpir", "eksportuj", "remanenty") == 0
    wyjscie = capsys.readouterr().out
    assert f"eksport: {sciezka}" in wyjscie
    assert sciezka.exists()

    wiersze = _wiersze_csv(sciezka)
    assert len(wiersze) == 1
    assert wiersze[0]["rok"] == "2026"
    assert _liczba_wpisow_dziennika(repo) == wpisow_przed


# --- zamkniecia ---


def test_zamkniecia_pusta_baza_odmawia_i_nie_pisze_pliku(repo, capsys):
    assert _uruchom(repo, "kpir", "eksportuj", "zamkniecia") == 0
    wyjscie = capsys.readouterr().out
    assert "Brak zamknięć miesięcy" in wyjscie
    assert not (repo / "dane" / "eksport" / "zamkniecia.csv").exists()


def test_zamkniecia_reeksport_na_zadanie_bez_nowej_mutacji(repo, capsys):
    assert _uruchom(repo, "kpir", "zamknij", "--okres", "2026-07") == 0
    capsys.readouterr()
    wpisow_przed = _liczba_wpisow_dziennika(repo)

    sciezka = repo / "dane" / "eksport" / "zamkniecia.csv"
    assert sciezka.exists()
    sciezka.unlink()

    assert _uruchom(repo, "kpir", "eksportuj", "zamkniecia") == 0
    wyjscie = capsys.readouterr().out
    assert f"eksport: {sciezka}" in wyjscie
    assert sciezka.exists()

    wiersze = _wiersze_csv(sciezka)
    assert wiersze[0]["okres"] == "2026-07"
    assert _liczba_wpisow_dziennika(repo) == wpisow_przed
