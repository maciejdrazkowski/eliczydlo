"""Odmowy `ksiegi polityka ustal` z wiersza poleceń.

Zapis poprawnej polityki i `ksiegi polityka pokaz` mają testy w
`test_cli_ksiegi_zamkniecie.py`. Tutaj są pomyłki, które właściciel może popełnić
wpisując polecenie: pusta uchwała, data inna niż pierwszy dzień roku obrotowego,
konto emerytalne spoza analityki 405 i dzień bez okresu obrotowego. Każda odmowa
zostawia bazę bez wiersza, co sprawdza `pokaz`, który kończy się kodem 1.

Przepisy: UoR art. 8 ust. 2 (zmiana polityki od pierwszego dnia roku obrotowego),
art. 32 ust. 7 i 8 pkt 2 (amortyzacja bilansowa spółki kapitałowej).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)


@pytest.fixture
def spolka_z_okresem(tmp_path: Path) -> Path:
    """Spółka z okresem 2027, planem kont z analityką 405.EMER i bez żadnej polityki rachunkowości."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main([
        "--config", str(plik), "ksiegi", "okres", "otworz",
        "--nazwa", "2027", "--od", _START.isoformat(), "--do", _KONIEC.isoformat(),
    ]) == 0
    conn = db.polacz(wynik.sciezka_bazy)
    uslugi_ksiegi.zasiej_plan_kont(
        conn, kontekst=kontekst_testowy("plan kont"), obowiazuje_od=_START
    )
    uslugi_ksiegi.dodaj_konto(
        conn,
        kontekst=kontekst_testowy("plan kont"),
        numer="405.EMER",
        nazwa="Składki emerytalne",
        rodzaj="wynikowe",
        typ_salda="Wn",
        obowiazuje_od=_START,
    )
    conn.close()
    return plik


def _ustal(plik: Path, *dodatkowe: str) -> int:
    """Polecenie z kompletem pozycji; `dodatkowe` nadpisują pozycje (argparse bierze ostatnią)."""
    return main([
        "--config", str(plik), "ksiegi", "polityka", "ustal",
        "--od", "2027-01-01",
        "--uchwala-data", "2026-12-15",
        "--uchwala", "Uchwała nr 1/2026 Zgromadzenia Wspólników",
        "--zalacznik", "5",
        "--wariant", "porownawczy",
        "--odroczony-podatek", "pominiety",
        "--amortyzacja-bilansowa", "wlasna",
        "--prog-istotnosci", "500,00",
        "--leasing", "podatkowy",
        "--przeplywy", "pominiety",
        *dodatkowe,
    ])


def _brak_polityki_na_dzien(plik: Path, capsys) -> None:
    assert main(["--config", str(plik), "ksiegi", "polityka", "pokaz", "--na-dzien", "2027-06-01"]) == 1
    assert "nie ma ustalonej polityki" in capsys.readouterr().out


def _odmowa_ustal(plik: Path, capsys, tresc: str, *dodatkowe: str) -> None:
    """Odmowa idzie jako `BŁĄD:` i kod 1, bez śladu stosu, i nie zapisuje polityki."""
    assert _ustal(plik, *dodatkowe) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    assert tresc in wyjscie
    _brak_polityki_na_dzien(plik, capsys)


def test_ustal_bez_oznaczenia_uchwaly_odmawia(spolka_z_okresem: Path, capsys) -> None:
    _odmowa_ustal(spolka_z_okresem, capsys, "wymaga oznaczenia uchwały", "--uchwala", " ")


def test_ustal_od_dnia_innego_niz_pierwszy_odmawia(spolka_z_okresem: Path, capsys) -> None:
    _odmowa_ustal(spolka_z_okresem, capsys, "pierwszego dnia roku obrotowego", "--od", "2027-03-01")


def test_ustal_dla_dnia_bez_okresu_odmawia(spolka_z_okresem: Path, capsys) -> None:
    _odmowa_ustal(spolka_z_okresem, capsys, "nie ma okresu obrotowego", "--od", "2028-01-01")


def test_konto_emerytalne_spoza_analityki_405_odmawia(spolka_z_okresem: Path, capsys) -> None:
    _odmowa_ustal(spolka_z_okresem, capsys, "nie jest analityką konta 405", "--konto-emerytalne", "401.EMER")


def test_konto_emerytalne_z_analityka_405_zapisuje(spolka_z_okresem: Path) -> None:
    assert _ustal(spolka_z_okresem, "--konto-emerytalne", "405.EMER") == 0


def test_konto_emerytalne_spoza_planu_kont_odmawia(spolka_z_okresem: Path, capsys) -> None:
    _odmowa_ustal(spolka_z_okresem, capsys, "nie ma w planie kont", "--konto-emerytalne", "405.EMRE")


def test_obroty_na_dzien_poza_okresem_odmawia_komunikatem(spolka_z_okresem: Path, capsys) -> None:
    """Dzień 1.02.2028 leży poza okresem 2027. Odmowa idzie jako `BŁĄD:` i kod 1, bez śladu
    stosu. Przed poprawką `ValueError` wylatuje z `main`, bo łapany jest tylko błąd programu."""
    assert main([
        "--config", str(spolka_z_okresem), "ksiegi", "obroty", "--okres", "1", "--na-dzien", "2028-02-01",
    ]) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    assert "leży poza okresem obrotowym „2027”" in wyjscie


def test_ksieguj_z_data_zaksiegowania_przed_operacja_odmawia(spolka_z_okresem: Path, capsys) -> None:
    """Data księgowania 9.03.2027 wypada przed datą operacji 10.03.2027. Odmowa jak wyżej,
    dekret nie powstaje."""
    assert main([
        "--config", str(spolka_z_okresem), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-10", "--data-ksiegowania", "2027-03-09",
        "--opis", "Faktura sprzedaży 1/2027",
        "--pozycja", "100:Wn:100,00", "--pozycja", "700:Ma:100,00",
    ]) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    assert "wcześniejsza niż data operacji" in wyjscie


def test_pozycja_bez_kwoty_odmawia_komunikatem(spolka_z_okresem: Path, capsys) -> None:
    """Pozycja „100:Wn” nie ma kwoty, więc parser odmawia zanim cokolwiek trafi do dekretu."""
    assert main([
        "--config", str(spolka_z_okresem), "ksiegi", "dekret", "ksieguj",
        "--data-operacji", "2027-03-10", "--data-ksiegowania", "2027-03-10",
        "--opis", "Faktura sprzedaży 1/2027",
        "--pozycja", "100:Wn", "--pozycja", "700:Ma:100,00",
    ]) == 1
    wyjscie = capsys.readouterr().out
    assert wyjscie.startswith("BŁĄD: ")
    assert "nie ma formatu KONTO:STRONA:KWOTA" in wyjscie
