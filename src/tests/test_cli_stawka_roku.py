"""Zmiana stawki amortyzacyjnej na rok z wiersza poleceń (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT).

Test jedzie przez `main(argv)`, czyli tę drogę, którą uruchamia użytkownik. Liczby: maszyna
100 000 zł, KŚT 803 (Wykaz 14 %), w 2027 podwyższenie do 20 % daje odpis roczny 20 000,00 zł;
zmiana za 2026 jest odmową."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-15\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_zmiana_stawki_na_2027_z_wiersza_polecen(repo, capsys):
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-15",
            "--wartosc", "0", "--spis-pusty",
        )
        == 0
    )
    assert (
        _uruchom(
            repo, "kpir", "srodek-trwaly", "przyjmij",
            "--nazwa", "Maszyna", "--kst", "803", "--data", "2026-01-15",
            "--wartosc", "100000", "--stawka", "0.14",
        )
        == 0
    )
    capsys.readouterr()

    kod = _uruchom(
        repo, "srodki-trwale", "zmien-stawke",
        "--id", "1", "--rok", "2027", "--stawka", "0.20", "--podstawa", "szybki_postep",
    )
    assert kod == 0
    assert "Ustalono stawkę 0.20 dla składnika id=1 za 2027 rok" in capsys.readouterr().out
    # Skutek w bazie, nie tylko komunikat: wiersz za 2027 z przypadkiem i stawką z wiersza poleceń.
    from eliczydlo.core import db

    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersze = conn.execute(
            "SELECT srodek_trwaly_id, rok, stawka, podstawa FROM srodek_stawka_roku WHERE rok = 2027"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(1, 2027, "0.20", "szybki_postep")]


def test_zmiana_za_2026_z_wiersza_polecen_jest_odmowa(repo, capsys):
    assert (
        _uruchom(
            repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-15",
            "--wartosc", "0", "--spis-pusty",
        )
        == 0
    )
    _uruchom(
        repo, "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Maszyna", "--kst", "803", "--data", "2026-01-15",
        "--wartosc", "100000", "--stawka", "0.14",
    )
    capsys.readouterr()

    kod = _uruchom(
        repo, "srodki-trwale", "zmien-stawke",
        "--id", "1", "--rok", "2026", "--stawka", "0.20", "--podstawa", "szybki_postep",
    )
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD:")
    assert "2026" in wyjscie
