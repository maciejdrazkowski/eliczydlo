"""`ksiegi wydruk-dziennika`, `ksiegi osoba pokaz` i `ksiegi polityka dokumentacja`
z wiersza poleceń.

Jadą przez `main(argv)`, tą samą drogą co użytkownik w konsoli. Wydruk, który czytają
okno i strona, jest tym samym plikiem co z CLI, więc sprawdzamy plik, nie
napis z konsoli.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KsiegiError
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka z o.o. z okresem obrotowym, planem kont i osobą odpowiedzialną."""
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
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    assert main(["--config", str(plik), "ksiegi", "osoba", "ustal",
                 "--nazwa", "Anna Testowa", "--od", _START.isoformat()]) == 0
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    return plik


def _dekret(plik: Path, *, dzien: str = "2027-03-01") -> None:
    assert main(["--config", str(plik), "ksiegi", "dekret", "ksieguj",
                 "--data-operacji", dzien, "--data-ksiegowania", dzien,
                 "--opis", "FV 1/2027",
                 "--pozycja", "200:Wn:100,00",
                 "--pozycja", "700:Ma:100,00"]) == 0


def _polityka(plik: Path, *metoda: str) -> int:
    return main([
        "--config", str(plik), "ksiegi", "polityka", "ustal",
        "--od", _START.isoformat(),
        "--uchwala-data", "2026-12-15",
        "--uchwala", "Uchwała nr 1/2026 Zgromadzenia Wspólników",
        "--zalacznik", "5",
        "--wariant", "porownawczy",
        "--odroczony-podatek", "pominiety",
        "--amortyzacja-bilansowa", "wlasna",
        "--prog-istotnosci", "10000",
        "--leasing", "bilansowy",
        "--przeplywy", "pominiety",
        *metoda,
    ])


def test_osoba_pokaz_wypisuje_wskazanie_z_data(spolka: Path, capsys) -> None:
    capsys.readouterr()
    assert main(["--config", str(spolka), "ksiegi", "osoba", "pokaz"]) == 0
    wyjscie = capsys.readouterr().out
    assert "Anna Testowa" in wyjscie
    assert _START.isoformat() in wyjscie


def test_osoba_pokaz_bez_wskazania_nie_wypisuje_osoby(tmp_path: Path, capsys) -> None:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "bez-osoby",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    capsys.readouterr()
    assert main(["--config", str(wynik.plik_config), "ksiegi", "osoba", "pokaz"]) == 0
    assert "Anna Testowa" not in capsys.readouterr().out


def test_wydruk_dziennika_zapisuje_plik_ze_stronami_i_oznaczeniem(spolka: Path) -> None:
    _dekret(spolka)
    _dekret(spolka, dzien="2027-03-02")

    assert main(["--config", str(spolka), "ksiegi", "wydruk-dziennika",
                 "--okres", "1", "--data-sporzadzenia", "2028-01-10"]) == 0

    plik = spolka.parent / "20_BIEZACE" / "2027" / "ksiegi" / "dziennik-2027-01-01_2027-12-31.txt"
    tekst = plik.read_text(encoding="utf-8")
    assert tekst.startswith("Testowa sp. z o.o.\n")
    assert "Strona 1 z 1, pierwsza strona, ostatnia strona" in tekst
    assert "Program: eLiczydło " in tekst
    assert "Data sporządzenia: 2028-01-10" in tekst
    assert "Suma ciągła za rok obrotowy: obroty Wn 200.00, Ma 200.00" in tekst


def test_wydruk_dziennika_bez_okresu_odmawia(spolka: Path) -> None:
    """Grupa `ksiegi` nie łapie wyjątków domenowych: odmowa dochodzi do wołającego jako
    `KsiegiError` z kodem, bez zmiany typu i bez pliku."""
    with pytest.raises(KsiegiError) as blad:
        main(["--config", str(spolka), "ksiegi", "wydruk-dziennika",
              "--okres", "999", "--data-sporzadzenia", "2028-01-10"])
    assert blad.value.kod == "ksiegi.okres_nieistnieje"


def test_polityka_dokumentacja_bez_metody_mowi_o_braku(spolka: Path, capsys) -> None:
    assert _polityka(spolka) == 0
    capsys.readouterr()

    assert main(["--config", str(spolka), "ksiegi", "polityka", "dokumentacja",
                 "--na-dzien", "2027-06-01"]) == 0
    plik = spolka.parent / "20_BIEZACE" / "2027" / "ksiegi" / "dokumentacja-polityki-2027-06-01.txt"
    tekst = plik.read_text(encoding="utf-8")
    assert tekst.startswith("Dokumentacja przyjętych zasad (polityki) rachunkowości\n")
    assert "Uchwała z dnia 2026-12-15: Uchwała nr 1/2026 Zgromadzenia Wspólników." in tekst
    assert "Brak wpisu: metoda wyceny nie została zapisana" in tekst
    assert "\n200 | " in tekst, "plan kont czynny na dzień nie trafił do dokumentacji"
    assert "Osoba odpowiedzialna za zapisy od 2027-01-01: Anna Testowa." in tekst


def test_polityka_dokumentacja_z_metoda_drukuje_metode(spolka: Path) -> None:
    metoda = "Środki trwałe według ceny nabycia, amortyzacja liniowa."
    assert _polityka(spolka, "--metoda-wyceny", metoda) == 0
    assert main(["--config", str(spolka), "ksiegi", "polityka", "dokumentacja",
                 "--na-dzien", "2027-06-01"]) == 0
    plik = spolka.parent / "20_BIEZACE" / "2027" / "ksiegi" / "dokumentacja-polityki-2027-06-01.txt"
    tekst = plik.read_text(encoding="utf-8")
    assert metoda in tekst
    assert "Brak wpisu" not in tekst


def test_polityka_dokumentacja_bez_polityki_odmawia(spolka: Path) -> None:
    with pytest.raises(KsiegiError) as blad:
        main(["--config", str(spolka), "ksiegi", "polityka", "dokumentacja",
              "--na-dzien", "2027-06-01"])
    assert blad.value.kod == "ksiegi.polityka_nieustalona"
    assert not (spolka.parent / "20_BIEZACE" / "2027" / "ksiegi"
                / "dokumentacja-polityki-2027-06-01.txt").exists()


def test_dekret_zastepczy_z_cli_wymaga_uzasadnienia(spolka: Path, capsys) -> None:
    """`--typ-dowodu zastepczy` bez `--uzasadnienie-dowodu` jest odmową kodem 1 i nie
    zostawia dekretu; z uzasadnieniem zapis przechodzi i niesie typ w bazie."""
    polecenie = ["--config", str(spolka), "ksiegi", "dekret", "ksieguj",
                 "--data-operacji", "2027-03-01", "--data-ksiegowania", "2027-03-01",
                 "--opis", "paragon", "--typ-dowodu", "zastepczy",
                 "--pozycja", "200:Wn:100,00", "--pozycja", "700:Ma:100,00"]
    with pytest.raises(KsiegiError) as blad:
        main(polecenie)
    assert blad.value.kod == "ksiegi.dowod_zastepczy_bez_uzasadnienia"

    assert main([*polecenie, "--uzasadnienie-dowodu",
                 "Sprzedawca nie wystawia duplikatu paragonu."]) == 0
    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        wiersz = conn.execute(
            "SELECT typ_dowodu, uzasadnienie_dowodu FROM dekret"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersz] == [
        ("zastepczy", "Sprzedawca nie wystawia duplikatu paragonu.")
    ]
