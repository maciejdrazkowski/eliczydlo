"""`rozliczenie status` z wiersza poleceń (V-11).

Jedyna droga, żeby PRZED kliknięciem w oknie zobaczyć powód, dla którego
`uslugi.rozliczenie.waliduj_gotowosc_miesiaca` / `waliduj_gotowosc_wysylki`
odmówi zamknięcia miesiąca albo wysyłki JPK_V7M. Polecenie jest czystym
ODCZYTEM — testy pilnują też, że nie zostawia śladu w dzienniku zdarzeń
(`uslugi.rozliczenie` nie otwiera `core.transakcja.transakcja`).

Testy jadą przez `main(argv)`, tą samą drogą co właściciel — wzorzec z
`test_cli_jpk_st.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow_w_pliku
from tests.test_bank_dopasowanie import _dodaj_pozycje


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
    zasiej_zbieg_tytulow_w_pliku(tmp_path / "dane" / "k.db")
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _liczba_wpisow_dziennika(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    finally:
        conn.close()


def test_miesiac_bez_problemow_konczy_sie_zerem(repo, capsys):
    """Baza świeżo zmigrowana (przez samo polecenie) nie ma żadnego
    dokumentu ani faktury — nic nie może blokować."""
    assert _uruchom(repo, "rozliczenie", "status", "--okres", "2026-08") == 0

    wydruk = capsys.readouterr().out
    assert "Stan rozliczenia miesiąca 2026-08" in wydruk
    assert "Blokują zamknięcie miesiąca (0)" in wydruk
    assert "Blokują wysyłkę deklaracji (0)" in wydruk
    assert "Można zamknąć miesiąc: TAK" in wydruk


def test_dokument_leżący_bez_ksiegowania_blokuje_obie_kategorie(repo, capsys):
    """Dowód zarejestrowany, a nigdzie niezaksięgowany, blokuje I
    zamknięcie miesiąca, I wysyłkę JPK_V7M — `uslugi.rozliczenie
    ._problemy_dokumenty` ustawia `blokuje_zamkniecie=blokuje_wysylke=True`
    dla tej kategorii. Wydruk ma pokazać go w OBU listach, nie tylko w
    jednej."""
    dowod = repo / "dowod.pdf"
    dowod.write_bytes(b"tresc-dowodu")
    assert (
        _uruchom(
            repo,
            "dokumenty",
            "dodaj",
            str(dowod),
            "--rodzaj",
            "faktura_zakupu",
            "--data",
            "2026-08-15",
        )
        == 0
    )
    capsys.readouterr()  # wyczyść wydruk polecenia `dokumenty dodaj`

    assert _uruchom(repo, "rozliczenie", "status", "--okres", "2026-08") == 1

    wydruk = capsys.readouterr().out
    assert "Blokują zamknięcie miesiąca (1)" in wydruk
    assert "Blokują wysyłkę deklaracji (1)" in wydruk
    assert "niezaksięgowany" in wydruk
    assert "Można zamknąć miesiąc: NIE" in wydruk


def test_nieblokujaca_pozycja_wyciagu_jest_wypisana_a_miesiac_sie_nie_blokuje(repo, capsys):
    """C160#1: pozycja wyciągu bez faktury z sierpnia 2026 nie blokuje miesiąca, ale konsola ma ją wypisać, tak jak
    okno i strona. Bez tego wypisania problem nieblokujący był widoczny tylko w oknie."""
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        _dodaj_pozycje(conn, data_waluty="2026-08-15", opis="Przelew testowy")
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    assert _uruchom(repo, "rozliczenie", "status", "--okres", "2026-08") == 0

    wyjscie = capsys.readouterr().out
    assert "Nieblokujące, do wiadomości (1)" in wyjscie
    assert "Przelew testowy" in wyjscie


def test_status_nie_zostawia_wpisu_w_dzienniku(repo):
    """`rozliczenie status` jest czystym odczytem (docstring modułu
    `uslugi.rozliczenie`, rozdział „Czego tu NIE ma") — nie wolno mu
    zaśmiecać dziennika zdarzeń wpisem „obejrzano stan miesiąca"."""
    _uruchom(repo, "rozliczenie", "status", "--okres", "2026-08")
    assert _liczba_wpisow_dziennika(repo) == 0


def test_blokada_kroku_5_nie_drukuje_wysylki_jako_mozliwej(repo, capsys):
    """Recenzja: CLI drukowało „można wysłać” z samego `PozycjaWysylki.mozna_wyslac`, choć okno blokuje przycisk przy
    blokadzie kroku 5. Dowód bez księgowania blokuje wysyłkę JPK_V7M, więc wiersz JPK ma być „nie można wysłać”
    z powodem, a nie „można wysłać”.

    MUTACJA-DOWOD: powrót do samego `mozna_wyslac` — wiersz JPK pisze „można wysłać”.
    """
    dowod = repo / "dowod-krok5.pdf"
    dowod.write_bytes(b"tresc-dowodu-krok5")
    assert (
        _uruchom(
            repo,
            "dokumenty",
            "dodaj",
            str(dowod),
            "--rodzaj",
            "faktura_zakupu",
            "--data",
            "2026-08-16",
        )
        == 0
    )
    capsys.readouterr()

    _uruchom(repo, "rozliczenie", "status", "--okres", "2026-08")

    wydruk = capsys.readouterr().out
    wiersze_wysylki = [w for w in wydruk.splitlines() if w.strip().startswith(("JPK_V7M:", "JPK_V7K:", "KSeF:"))]
    assert wiersze_wysylki, wydruk
    assert all("nie można wysłać" in w for w in wiersze_wysylki if w.strip().startswith("JPK")), wydruk
    assert "można wysłać" not in " ".join(wiersze_wysylki).replace("nie można wysłać", "")
