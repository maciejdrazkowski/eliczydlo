"""Podpolecenia parytetu z oknem.

Test od strony odbiorcy: polecenie uruchomione przez `main(argv)`, tą
samą drogą co właściciel, a asercja idzie na WIERSZ w bazie, wpis w
`dziennik_zdarzen` albo plik na dysku, nie na napis w konsoli (reguła 3).
"""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow_w_pliku


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "biezace").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zapytaj(repo: Path, sql: str, *parametry: object) -> list[sqlite3.Row]:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, parametry).fetchall()
    finally:
        conn.close()


def _dziennik(repo: Path, operacja: str) -> list[sqlite3.Row]:
    return _zapytaj(
        repo, "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", operacja
    )


def test_rozliczenie_kontrola_zakoncz_zapisuje_dziennik(repo):
    assert _uruchom(repo, "rozliczenie", "kontrola-zakoncz", "--okres", "2026-01") == 0
    wpisy = _dziennik(repo, "kontrola_miesiaca.zakonczona")
    assert len(wpisy) == 1
    assert '"2026-01"' in wpisy[0]["dane_po"]
    assert wpisy[0]["source"] == "cli"


def test_ubezpieczony_okres_i_ulga_przez_cli(repo, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("87010112345\n"))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 0
    osoby = _zapytaj(repo, "SELECT id FROM ubezpieczony")
    assert len(osoby) == 1
    # PESEL nie może wyjść na konsolę ani do dziennika.
    assert "87010112345" not in capsys.readouterr().out
    assert all(
        "87010112345" not in (w["dane_po"] or "") for w in _dziennik(repo, "ubezpieczony_zapisany")
    )

    assert _uruchom(
        repo, "podatki", "okres-ubezpieczenia",
        "--ubezpieczony", str(osoby[0]["id"]), "--kod-tytulu", "05 11 00",
        "--od", "2026-01-01", "--zakres", "emerytalne", "zdrowotne",
        "--podstawa-zdrowotnej", "dochod",
    ) == 0
    okresy = _zapytaj(repo, "SELECT id FROM okres_ubezpieczenia")
    assert len(okresy) == 1
    assert len(_dziennik(repo, "okres_ubezpieczenia_zapisany")) == 1

    assert _uruchom(
        repo, "podatki", "ulga-skladkowa",
        "--okres-ubezpieczenia", str(okresy[0]["id"]), "--rodzaj", "maly_zus_plus",
        "--od", "2026-01-01", "--do", "2026-12-31",
        "--podstawa-prawna", "art. 18c ustawy o systemie ubezpieczeń",
    ) == 0
    assert len(_zapytaj(repo, "SELECT id FROM ulga_skladkowa")) == 1


def test_profil_ubezpieczonego_bez_peselu_odmawia(repo, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert _uruchom(
        repo, "podatki", "profil-ubezpieczonego",
        "--imie", "Anna", "--nazwisko", "Testowa", "--rola", "wlasciciel",
    ) == 1
    assert not (repo / "dane" / "k.db").exists()


def test_wydruk_skladki_zapisuje_plik(repo):
    zasiej_zbieg_tytulow_w_pliku(repo / "dane" / "k.db")
    assert _uruchom(repo, "podatki", "wydruk-skladki", "--miesiac", "2026-03") == 0
    pliki = list((repo / "biezace").rglob("*-skladka-zdrowotna-podglad.md"))
    assert len(pliki) == 1


def test_ustawienia_firma_zapisuje_dziennik_i_nie_rusza_configu(repo, capsys):
    przed = (repo / "config.toml").read_bytes()
    assert _uruchom(
        repo, "ustawienia", "firma", "--zmien", "firma.nazwa=Nowa Nazwa", "--od", "2026-02-01"
    ) == 0
    assert (repo / "config.toml").read_bytes() == przed
    wpisy = _dziennik(repo, "ustawienia_zapisz_dane_firmy")
    assert len(wpisy) == 1
    assert "Nowa Nazwa" in wpisy[0]["dane_po"]
    assert '"z_wartosci": "Testowa"' in wpisy[0]["dane_po"]
    assert 'nazwa = "Nowa Nazwa"' in capsys.readouterr().out


def test_ustawienia_firma_nieznany_klucz_odmawia(repo):
    assert _uruchom(
        repo, "ustawienia", "firma", "--zmien", "firma.cokolwiek=x", "--od", "2026-02-01"
    ) == 1
    assert not (repo / "dane" / "k.db").exists()


def test_ustawienia_srodowisko_ksef_wymaga_potwierdzenia(repo):
    assert _uruchom(repo, "ustawienia", "srodowisko-ksef", "--na", "prod") == 1
    assert _dziennik(repo, "ksef_zmiana_srodowiska") == []

    assert _uruchom(
        repo, "ustawienia", "srodowisko-ksef", "--na", "prod", "--potwierdzam-srodowisko"
    ) == 0
    wpisy = _dziennik(repo, "ksef_zmiana_srodowiska")
    assert len(wpisy) == 1
    assert '"prod"' in wpisy[0]["dane_po"]
    assert '"test"' in wpisy[0]["dane_przed"]


def _dwa_dokumenty(repo: Path) -> tuple[int, int]:
    for nazwa, tresc in (("a.pdf", b"%PDF a"), ("b.pdf", b"%PDF b")):
        plik = repo / nazwa
        plik.write_bytes(tresc)
        assert _uruchom(
            repo, "dokumenty", "dodaj", str(plik), "--rodzaj", "faktura_zakupu",
            "--numer", "FV 1/2026", "--nip", "5250001009",
        ) == 0
    ids = [int(w["id"]) for w in _zapytaj(repo, "SELECT id FROM dokument ORDER BY id")]
    return ids[0], ids[1]


def test_dokumenty_duplikat_zapisuje_rozstrzygniecie(repo):
    a, b = _dwa_dokumenty(repo)
    assert _uruchom(repo, "dokumenty", "duplikat", "--dokument", str(b), "--duplikat-z", str(a)) == 0
    assert [w["rozstrzygniecie"] for w in _zapytaj(repo, "SELECT * FROM rozstrzygniecie_duplikatu")] == [
        "duplikat"
    ]
    assert len(_dziennik(repo, "duplikat_dokumentu_oznaczony")) == 1
    assert len(_zapytaj(repo, "SELECT id FROM dokument")) == 2


def test_dokumenty_nie_duplikat_zapisuje_rozstrzygniecie(repo):
    a, b = _dwa_dokumenty(repo)
    assert _uruchom(
        repo, "dokumenty", "nie-duplikat", "--dokument", str(a), "--porownany-z", str(b)
    ) == 0
    assert [w["rozstrzygniecie"] for w in _zapytaj(repo, "SELECT * FROM rozstrzygniecie_duplikatu")] == [
        "nie_duplikat"
    ]
    assert len(_dziennik(repo, "duplikat_dokumentu_odrzucony")) == 1


def test_diagnostyka_stan_wypisuje_obszary(repo, capsys):
    assert _uruchom(repo, "diagnostyka", "stan") == 0
    wyjscie = capsys.readouterr().out
    assert "Migracje" in wyjscie
    assert "Zdarzenia z ostatniej doby" in wyjscie


def test_kpir_eksportuj_ksiega_pisze_ten_sam_plik_co_okno(repo):
    assert _uruchom(repo, "kpir", "eksportuj", "ksiega", "--rok", "2026") == 0
    assert (repo / "dane" / "eksport" / "kpir-2026.csv").is_file()


def test_backup_integralnosc_zapisuje_dziennik(repo):
    assert _uruchom(repo, "backup", "integralnosc") == 0
    wpisy = _dziennik(repo, "backup_sprawdz_integralnosc")
    assert len(wpisy) == 1
    assert '"ok"' in wpisy[0]["dane_po"]
