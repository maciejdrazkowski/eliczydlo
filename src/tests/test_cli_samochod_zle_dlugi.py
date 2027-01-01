"""Koszt samochodu osobowego i ulga na złe długi z wiersza poleceń.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel. Wartości liczone ręcznie:
* samochód spalinowy 120 g/km ma limit 100 000 zł (kategoria c, art. 16 ust. 1 pkt 4 lit. c CIT);
* używanie w użytku mieszanym: 25 % z 1000,00 zł to 250,00 zł nkup (art. 16 ust. 1 pkt 51 CIT),
  czyli 25000 groszy w ewidencji różnic.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_KST_SAMOCHOD_OSOBOWY = "741"


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z okresem obrotowym 2027 i zasianym planem kont, jak po założeniu w `inicjacja`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(), "--do", _KONIEC.isoformat()]) == 0
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    return plik


def _samochod(plik: Path) -> int:
    """Składnik przyjęty jako samochód osobowy (KST 741), 200 000 zł, stawka 20 %."""
    assert main([
        "--config", str(plik), "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Samochód służbowy", "--kst", _KST_SAMOCHOD_OSOBOWY, "--data", "2027-01-15",
        "--wartosc", "200000.00", "--stawka", "0.20",
    ]) == 0
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        return int(conn.execute("SELECT id FROM srodek_trwaly").fetchone()[0])
    finally:
        conn.close()


def _wiersze(plik: Path, sql: str) -> list[tuple]:
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        return [tuple(w) for w in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def test_ksiegi_amortyzacja_samochod_zapisuje_naped_i_emisje(spolka: Path) -> None:
    srodek = _samochod(spolka)

    kod = main(["--config", str(spolka), "ksiegi", "amortyzacja", "samochod",
                "--srodek", str(srodek), "--naped", "spalinowy", "--emisja-co2", "120"])

    assert kod == 0
    assert _wiersze(spolka, f"SELECT naped_samochodu, emisja_co2 FROM srodek_trwaly WHERE id = {srodek}") == [
        ("spalinowy", 120)
    ]


def test_ksiegi_amortyzacja_samochod_spalinowy_bez_emisji_odmawia(spolka: Path, capsys) -> None:
    srodek = _samochod(spolka)

    kod = main(["--config", str(spolka), "ksiegi", "amortyzacja", "samochod",
                "--srodek", str(srodek), "--naped", "spalinowy"])

    assert kod == 1
    assert "Traceback" not in capsys.readouterr().out
    assert _wiersze(spolka, f"SELECT naped_samochodu FROM srodek_trwaly WHERE id = {srodek}") == [(None,)]


def test_cit_samochod_nkup_uzywanie_ujmuje_25_procent(spolka: Path) -> None:
    kod = main(["--config", str(spolka), "cit", "samochod", "nkup",
                "--okres", "1", "--data", "2027-11-30", "--rodzaj", "uzywanie",
                "--kwota", "1000,00", "--opis", "Paliwo samochodu służbowego i prywatnego"])

    assert kod == 0
    assert _wiersze(
        spolka, "SELECT rodzaj, kwota_grosze, podstawa_prawna FROM roznica_podatkowa"
    )[0][:2] == ("nkup", 25000)


def test_cit_samochod_nkup_leasing_bez_danych_odmawia_bez_wiersza(spolka: Path, capsys) -> None:
    kod = main(["--config", str(spolka), "cit", "samochod", "nkup",
                "--okres", "1", "--data", "2027-11-30", "--rodzaj", "leasing",
                "--kwota", "4000,00", "--opis", "Leasing samochodu"])

    assert kod == 1
    assert "Traceback" not in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT COUNT(*) FROM roznica_podatkowa") == [(0,)]


def test_cit_zle_dlugi_kandydaci_w_pustych_ksiegach(spolka: Path, capsys) -> None:
    kod = main(["--config", str(spolka), "cit", "zle-dlugi", "kandydaci", "--na-dzien", "2027-07-01"])

    assert kod == 0
    assert "Brak rozrachunków" in capsys.readouterr().out


def test_cit_zle_dlugi_ujmij_nieistniejacego_rozrachunku_odmawia(spolka: Path, capsys) -> None:
    kod = main(["--config", str(spolka), "cit", "zle-dlugi", "ujmij",
                "--rozrachunek", "999", "--potwierdzam", "--na-dzien", "2026-07-01"])

    assert kod == 1
    assert "Traceback" not in capsys.readouterr().out
    assert _wiersze(spolka, "SELECT COUNT(*) FROM zly_dlug_cit") == [(0,)]
