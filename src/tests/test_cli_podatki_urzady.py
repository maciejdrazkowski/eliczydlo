"""`podatki urzady` z wiersza poleceń: wykaz urzędów skarbowych z pliku MF.

Komenda NIE otwiera bazy: wykaz to plik statyczny, nie dane podmiotu.
To, co wypisuje, musi być TĄ SAMĄ listą, którą program odmawia kodu
spoza wykazu (`podatki.urzedy`), dlatego test sprawdza też poszanowanie
`[sciezki] xsd` z configu.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_podatki_profil_kod_urzedu_z_configu import _XSD_PODSTAWIONY
from tests.test_podatki_urzedy import _odczyt_regexem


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


def test_szukaj_po_nazwie_bez_wzgledu_na_wielkosc_liter(repo, capsys):
    """Właściciel pisze „bolesław" małymi literami, wykaz trzyma WIELKIE."""
    assert _uruchom(repo, "podatki", "urzady", "--szukaj", "bolesław") == 0
    wydruk = capsys.readouterr().out
    assert "0202  URZĄD SKARBOWY W BOLESŁAWCU" in wydruk
    assert "KodyUrzedowSkarbowych_v8-0E.xsd" in wydruk


def test_szukaj_po_kodzie_daje_jeden_wiersz(repo, capsys):
    assert _uruchom(repo, "podatki", "urzady", "--szukaj", "1435") == 0
    wiersze = [
        w
        for w in capsys.readouterr().out.splitlines()
        if w[:4].replace(" ", "").isdigit() and "  " in w
    ]
    assert wiersze == ["1435  PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE"]


def test_bez_szukaj_daje_caly_wykaz_zgodny_z_xsd(repo, capsys):
    """Liczba pozycji w wydruku to liczba wyliczeń policzona niezależnie
    regexem po bajtach pliku XSD — bez dzielenia parsera z programem."""
    assert _uruchom(repo, "podatki", "urzady") == 0
    wydruk = capsys.readouterr().out
    oczekiwane = _odczyt_regexem()
    assert f"({len(oczekiwane)} pozycji" in wydruk
    for kod, nazwa in oczekiwane.items():
        assert f"{kod}  {nazwa}" in wydruk


def test_szukaj_bez_trafien_konczy_jedynka_z_komunikatem(repo, capsys):
    assert _uruchom(repo, "podatki", "urzady", "--szukaj", "nie-ma-takiego") == 1
    assert "Brak urzędów skarbowych" in capsys.readouterr().out


def test_szukaj_poszanowuje_podstawiony_katalog_xsd(tmp_path, capsys):
    """Katalog `[sciezki] xsd` z plikiem o TEJ SAMEJ nazwie, ale inną
    treścią: komenda widzi TEN plik, nie pakowany — inaczej podpowiedziałaby
    kod, którego program przy JPK by odmówił."""
    katalog = tmp_path / "xsd-podstawione"
    katalog.mkdir()
    (katalog / "KodyUrzedowSkarbowych_v8-0E.xsd").write_text(
        _XSD_PODSTAWIONY, encoding="utf-8", newline=""
    )
    (tmp_path / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        f'biezace = "biezace"\nxsd = "{katalog.as_posix()}"\n',
        encoding="utf-8",
    )
    argv = ["--config", str(tmp_path / "config.toml"), "podatki", "urzady"]

    assert main([*argv, "--szukaj", "0000"]) == 0
    assert "0000  URZĄD TESTOWY W TESTOWIE" in capsys.readouterr().out

    assert main([*argv, "--szukaj", "bolesławiec"]) == 1
    assert "Brak urzędów skarbowych" in capsys.readouterr().out
